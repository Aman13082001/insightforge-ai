import { useQuery } from '@tanstack/react-query'
import { backendFetch } from './backend'
import type { Evidence } from './types'

export type Provider = 'disabled' | 'mock' | 'groq' | 'gemini' | 'openai'
export type Status = { provider: Provider; state: 'disabled' | 'misconfigured' | 'ready' | 'configured'; database_access: 'dedicated_reader' | 'read_only_transaction' | 'unavailable'; synthetic_data: boolean; text_to_sql?: boolean; verified?: boolean }
export type Unit = 'usd' | 'ratio' | 'percent' | 'count' | 'number'
export type AgentEvidence = Omit<Evidence, 'periods'> & { id: string; periods: Evidence['periods'] | null }
export type ToolUpdate = { name: string; state: 'started' | 'completed' | 'failed' | 'rejected'; evidence_ids: string[]; elapsed_ms: number | null; message: string | null }
export type Chart = { evidence_id: string; title: string; kind: 'line' | 'bar'; unit: Unit; points: { label: string; value: string | null; expected: string | null }[] }
export type QueryMode = 'auto' | 'sql' | 'verified' | 'assisted'
export type SqlResult = { evidence_id: string; columns: { name: string; unit: Unit | null }[]; rows: (string | null)[][]; truncated: boolean; execution_ms: number }
export type Answer = {
  kind: 'answer' | 'clarification' | 'unsupported' | 'abstained'; provider: Provider; executive_summary: string
  metrics: { evidence_id: string; key: string; label: string; value: string; unit: Unit }[]
  evidence: AgentEvidence[]; charts: Chart[]; ranked_contributions: { evidence_id: string; dimension: string; label: string; value: string; unit: Unit }[]
  suggested_followups: string[]; limitations: string[]; tools: ToolUpdate[]; elapsed_ms: number
  sql_result?: SqlResult | null
  semantic_verification?: { method: 'independent_contract'; proposal: 'matched' | 'corrected' | 'unavailable'; metrics: string[]; dimensions: string[]; filters: Record<string, string | number>; observations: string[]; hypotheses: string[] } | null
}
export type ChatMessage = { role: 'user' | 'assistant'; content: string }
type ChatEvent = { type: 'started'; provider: Provider } | { type: 'tool'; tool: ToolUpdate }
  | { type: 'answer'; answer: Answer } | { type: 'error'; code: string; message: string } | { type: 'heartbeat' }

export function useAiStatus() {
  return useQuery({ queryKey: ['ai-status'], staleTime: 15_000, queryFn: async ({ signal }) => {
    const response = await backendFetch('/api/v1/ai/status', {}, signal, 8000)
    if (!response.ok) throw new Error('The analyst status endpoint could not be reached.')
    return response.json() as Promise<Status>
  } })
}

export async function askAnalyst(question: string, history: ChatMessage[], signal: AbortSignal,
  onUpdate: (update: ToolUpdate) => void, mode: QueryMode = 'auto'): Promise<Answer> {
  const response = await backendFetch('/api/v1/ai/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson' },
    body: JSON.stringify({ question, history, stream: true, ...(mode !== 'auto' ? { query_mode: mode } : {}) }),
  }, signal, 60_000)
  if (!response.ok || !response.body) {
    const body = await response.json().catch(() => null)
    throw new Error(typeof body?.detail === 'string' ? body.detail : body?.detail?.message || 'The analyst request could not be completed.')
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const chunk = await reader.read()
      if (chunk.done) break
      buffer += decoder.decode(chunk.value, { stream: true })
      if (buffer.length > 2_000_000) throw new Error('The analyst response exceeds its display limit.')
      const lines = buffer.split('\n')
      buffer = lines.pop() ?? ''
      for (const line of lines) {
        if (!line) continue
        const event = JSON.parse(line) as ChatEvent
        if (event.type === 'tool') onUpdate(event.tool)
        if (event.type === 'answer') return event.answer
        if (event.type === 'error') throw new Error(event.message)
      }
    }
    throw new Error('The connection closed before the analyst returned an answer.')
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
