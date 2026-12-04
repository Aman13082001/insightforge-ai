import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AnalystPage from '../src/pages/Analyst'

const fetchMock = vi.fn<typeof fetch>()
const status = { provider: 'mock', state: 'ready', database_access: 'dedicated_reader', synthetic_data: true }

function renderAnalyst() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  return render(<QueryClientProvider client={client}><AnalystPage /></QueryClientProvider>)
}

function applicationStatus(state = status) {
  return new Response(JSON.stringify(state), { headers: { 'Content-Type': 'application/json' } })
}

async function ask(text: string) {
  await userEvent.type(await screen.findByLabelText('Business question'), text)
  await userEvent.click(screen.getByRole('button', { name: 'Ask analyst' }))
}

beforeEach(() => { fetchMock.mockReset(); vi.stubGlobal('fetch', fetchMock) })
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('AI Analyst', () => {
  it('shows provider availability without enabling chat when the provider is disabled', async () => {
    fetchMock.mockResolvedValue(applicationStatus({ ...status, provider: 'disabled', state: 'disabled' }))
    renderAnalyst()
    expect(await screen.findByText('Analyst unavailable')).toBeTruthy()
    expect(screen.queryByLabelText('Business question')).toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('renders streamed tool activity, verified metrics, and expandable SQL evidence in mock mode', async () => {
    const wire = [
      { type: 'started', provider: 'mock' },
      { type: 'tool', tool: { name: 'get_kpis', state: 'completed', evidence_ids: ['E1'], elapsed_ms: 30, message: null } },
      { type: 'answer', answer: { provider: 'mock', kind: 'answer', executive_summary: 'Revenue is verified against completed sales.',
        metrics: [{ evidence_id: 'E1', key: 'revenue', label: 'Revenue', value: '123.45', unit: 'usd' }],
        evidence: [{ id: 'E1', metric_name: 'revenue', numerical_evidence: { revenue: '123.45' }, periods: null, applied_filters: {},
          calculation_method: 'Summed completed sales', limitations: [], query_provenance: [{ source: 'retail_sales', sql: 'SELECT SUM(revenue) FROM retail_sales', parameters: {} }] }],
        ranked_contributions: [], charts: [], suggested_followups: [], limitations: [], tools: [], elapsed_ms: 55 } },
    ].map((event) => JSON.stringify(event)).join('\n') + '\n'
    fetchMock.mockResolvedValueOnce(applicationStatus()).mockResolvedValueOnce(new Response(wire))
    renderAnalyst()
    await ask('Revenue in 2025?')
    expect(await screen.findByText('Deterministic mock response')).toBeTruthy()
    expect(screen.getByText('$123.45')).toBeTruthy()
    expect(screen.getByText('Read financial KPIs')).toBeTruthy()
    await userEvent.click(screen.getByText('[E1] Revenue evidence and SQL'))
    expect(screen.getByText('SELECT SUM(revenue) FROM retail_sales')).toBeTruthy()
    expect(fetchMock.mock.calls[1][1]?.body).toContain('"stream":true')
  })

  it('cancels pending requests and re-enables the composer', async () => {
    let signal: AbortSignal | null | undefined
    fetchMock.mockResolvedValueOnce(applicationStatus()).mockImplementationOnce((_url, init) => {
      signal = init?.signal
      return new Promise((_resolve, reject) => signal?.addEventListener('abort', () => reject(signal?.reason), { once: true }))
    })
    renderAnalyst()
    await ask('Compare two periods')
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel analysis' }))
    await waitFor(() => expect(signal?.aborted).toBe(true))
    expect(await screen.findByText('Analysis cancelled.')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Ask analyst' })).toBeTruthy()
  })

  it('shows a useful provider failure and retains the submitted question', async () => {
    fetchMock.mockResolvedValueOnce(applicationStatus()).mockResolvedValueOnce(new Response(
      JSON.stringify({ type: 'error', code: 'timeout', message: 'The provider timed out.' }) + '\n',
    ))
    renderAnalyst()
    await ask('Revenue in Q4 2025?')
    expect((await screen.findByRole('alert')).textContent).toBe('The provider timed out.')
    expect(screen.getByText('Revenue in Q4 2025?')).toBeTruthy()
  })

  it('sends explicit SQL mode and shows exact rows with generated SQL provenance', async () => {
    const sql = 'SELECT SUM(revenue) AS revenue FROM public.retail_sales LIMIT 51'
    const answer = { provider: 'groq', kind: 'answer', executive_summary: 'The validated retail query returned 1 row [E1].',
      metrics: [], ranked_contributions: [], charts: [{ evidence_id: 'E1', title: 'Monthly revenue', kind: 'line', unit: 'usd',
        points: [{ label: '2025-01-01T00:00:00', value: '99.90', expected: null }] }],
      suggested_followups: [], limitations: [], tools: [], elapsed_ms: 100,
      semantic_verification: { method: 'independent_contract', proposal: 'corrected', metrics: ['revenue'], dimensions: ['month'],
        filters: {}, observations: ['Grouped by calendar month.'], hypotheses: [] },
      sql_result: { evidence_id: 'E1', rows: [['99.90']], columns: [{ name: 'revenue', unit: 'usd' }], truncated: false, execution_ms: 11 },
      evidence: [{ id: 'E1', metric_name: 'retail_sql', numerical_evidence: {}, periods: null, applied_filters: {},
        calculation_method: 'Validated read-only query', limitations: [], query_provenance: [{ source: 'retail_sales', sql, parameters: {} }] }],
    }
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ ...status, provider: 'groq', state: 'configured', text_to_sql: true })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ type: 'answer', answer }) + '\n'))
    renderAnalyst()
    await userEvent.selectOptions(await screen.findByLabelText('Query mode'), 'sql')
    await ask('Weekend revenue in 2025?')
    expect(await screen.findByText('Semantically verified retail SQL')).toBeTruthy()
    expect(await screen.findByRole('table', { name: 'Validated SQL results' })).toBeTruthy()
    expect(screen.getByRole('group', { name: 'Monthly revenue' })).toBeTruthy()
    expect(screen.getByText('99.90')).toBeTruthy()
    await userEvent.click(screen.getByText('[E1] Generated SQL and evidence'))
    expect(screen.getByText(sql)).toBeTruthy()
    await userEvent.click(screen.getByText('Verification and observations'))
    expect(screen.getByText('Grouped by calendar month.')).toBeTruthy()
    expect(fetchMock.mock.calls[1][1]?.body).toContain('"query_mode":"sql"')
  })

  it('shows abstention without presenting an unverified metric', async () => {
    const answer = { provider: 'groq', kind: 'abstained', executive_summary: 'The requested exclusion could not be verified.',
      metrics: [], ranked_contributions: [], evidence: [], charts: [], suggested_followups: [], limitations: [], tools: [], elapsed_ms: 25 }
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ ...status, provider: 'groq', state: 'configured', text_to_sql: true })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ type: 'answer', answer }) + '\n'))
    renderAnalyst()
    await ask('Revenue excluding Web orders in 2025?')
    expect(await screen.findByText('Analysis withheld')).toBeTruthy()
    expect(screen.getByText('The requested exclusion could not be verified.')).toBeTruthy()
    expect(screen.queryByRole('table', { name: 'Validated SQL results' })).toBeNull()
  })

  it('defaults to verified analysis and labels the hosted alternatives', async () => {
    const answer = { provider: 'disabled', kind: 'clarification', executive_summary: 'Choose a period.',
      metrics: [], ranked_contributions: [], evidence: [], charts: [], suggested_followups: [], limitations: [], tools: [], elapsed_ms: 5 }
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({
      ...status, provider: 'groq', state: 'configured', text_to_sql: true, verified: true,
    }))).mockResolvedValueOnce(new Response(JSON.stringify({ type: 'answer', answer }) + '\n'))
    renderAnalyst()
    const selector = await screen.findByLabelText<HTMLSelectElement>('Query mode')
    expect(selector.value).toBe('verified')
    expect(screen.getByRole('option', { name: 'AI-assisted analytics' })).toBeTruthy()
    expect(screen.getByRole('option', { name: 'AI-assisted SQL' })).toBeTruthy()
    await ask('Show total revenue.')
    expect(await screen.findByText('Choose a period.')).toBeTruthy()
    expect(fetchMock.mock.calls[1][1]?.body).toContain('"query_mode":"verified"')
  })
})
