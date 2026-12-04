import { Database, MessageCircle, Send, Sparkles, Square } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { askAnalyst, useAiStatus } from '../api/agent'
import type { Answer, Chart, ChatMessage, QueryMode, SqlResult, ToolUpdate, Unit } from '../api/agent'
import { EvidencePanel } from '../components/Evidence'
import { ErrorState, PageHeading, Skeleton } from '../components/State'
import { axisValue, currency, dateLabel, labelize } from '../lib/format'

const suggestions = [
  'Compare Q4 2025 against Q4 2024',
  'What drove the change in gross profit in 2025 versus 2024?',
  'Which products contributed most to revenue growth in 2025 versus 2024?',
  'Which categories had unusually high discounts in 2025?',
]
const verifiedSuggestions = [
  'What was total revenue in Q4 2025?',
  'Show gross profit by region in 2025.',
  'Show monthly revenue in 2025.',
]

const toolNames: Record<string, string> = {
  get_data_context: 'Read dataset coverage', get_kpis: 'Read financial KPIs', get_trends: 'Read metric trends',
  compare_periods: 'Compare periods', get_breakdown: 'Rank contributors', investigate_change: 'Reconcile financial changes',
  detect_anomalies: 'Check for anomalies', unrecognized_tool: 'Unrecognized tool',
  query_retail_sql: 'Validate and run retail SQL',
}

const hostedNames = { groq: 'Groq', gemini: 'Gemini', openai: 'OpenAI-compatible', mock: 'Mock', disabled: 'Disabled' }

function format(unit: Unit, value: string | null, change = false) {
  if (value === null) return '—'
  if (unit === 'usd') return currency(value)
  const number = Number(value)
  if (unit === 'ratio') return `${(number * 100).toFixed(2)}${change ? ' pp' : '%'}`
  if (unit === 'percent') return `${number.toFixed(2)}%`
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 4 }).format(number)
}

function AssistantChart({ chart }: { chart: Chart }) {
  const rows = chart.points.map((point) => ({ ...point, observed: point.value === null ? null : Number(point.value),
    baseline: point.expected === null ? null : Number(point.expected) }))
  const label = (text: string) => chart.kind === 'line' && /^\d{4}-\d{2}-\d{2}(?:T|$)/.test(text)
    ? dateLabel(text.slice(0, 10), 'short') : text
  const ticks = (value: number) => chart.unit === 'usd' ? axisValue('revenue', value) : format(chart.unit, String(value))
  const axes = <>
    <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 5" />
    <XAxis dataKey="label" tickFormatter={label} minTickGap={24} fontSize={11} axisLine={false} tickLine={false} stroke="var(--muted)" />
    <YAxis tickFormatter={ticks} width={62} fontSize={11} axisLine={false} tickLine={false} stroke="var(--muted)" />
    <Tooltip content={({ active, payload }) => {
      const point = payload?.[0]?.payload as typeof rows[number] | undefined
      return active && point ? <div className="chart-tooltip"><strong>{label(point.label)}</strong>
        <div><span>Observed</span><b>{format(chart.unit, point.value)}</b></div>
        {point.expected !== null && <div><span>Baseline</span><b>{format(chart.unit, point.expected)}</b></div>}</div> : null
    }} />
  </>
  return <section className="assistant-chart"><h3>{chart.title} <small>[{chart.evidence_id}]</small></h3>
    <div className="chart-frame" role="group" aria-label={chart.title}><ResponsiveContainer width="100%" height="100%" minWidth={0}>
      {chart.kind === 'line' ? <LineChart data={rows} accessibilityLayer>{axes}
        <Line dataKey="observed" stroke="var(--blue)" strokeWidth={2.3} isAnimationActive={false} dot={false} />
        {rows.some((point) => point.expected !== null) && <Line dataKey="baseline" stroke="var(--gold)" strokeDasharray="5 5" isAnimationActive={false} dot={false} />}
      </LineChart> : <BarChart data={rows} accessibilityLayer>{axes}<Bar dataKey="observed" fill="var(--blue)" maxBarSize={35} isAnimationActive={false} /></BarChart>}
    </ResponsiveContainer></div>
    <details className="chart-data"><summary>View chart values</summary><div className="table-scroll"><table><thead><tr><th>Label</th><th>Observed</th>{chart.kind === 'line' && <th>Baseline</th>}</tr></thead>
      <tbody>{chart.points.map((point) => <tr key={point.label}><th scope="row">{label(point.label)}</th><td>{format(chart.unit, point.value)}</td>{chart.kind === 'line' && <td>{format(chart.unit, point.expected)}</td>}</tr>)}</tbody>
    </table></div></details>
  </section>
}

function SqlRows({ result }: { result: SqlResult }) {
  return <section className="assistant-chart">
    <h3>Query results <small>[{result.evidence_id}]</small></h3>
    <p className="muted">{result.rows.length} {result.rows.length === 1 ? 'row' : 'rows'} shown · Database time {result.execution_ms} ms
      {result.truncated && ' · Result capped'}</p>
    {result.rows.length > 0 && <div className="table-scroll"><table aria-label="Validated SQL results">
      <thead><tr>{result.columns.map((column) => <th key={column.name} scope="col">{labelize(column.name)}</th>)}</tr></thead>
      <tbody>{result.rows.map((row, rowIndex) => <tr key={rowIndex}>{row.map((value, i) =>
        <td key={result.columns[i].name}>{value ?? 'Unavailable'}</td>)}</tr>)}</tbody>
    </table></div>}
  </section>
}

function AnswerView({ answer }: { answer: Answer }) {
  return <div className="assistant-answer">
    <span className="assistant-response-label">{answer.kind === 'abstained' ? 'Analysis withheld' : answer.semantic_verification ? 'Semantically verified retail SQL' : answer.sql_result ? 'Validated retail SQL' : answer.provider === 'mock' ? 'Deterministic mock response' : 'Evidence-verified analyst response'}</span>
    <p>{answer.executive_summary}</p>
    {answer.metrics.length > 0 && <dl className="assistant-metrics">
      {answer.metrics.map((claim) => <div key={`${claim.evidence_id}-${claim.key}`}><dt>{claim.label}</dt>
        <dd>{format(claim.unit, claim.value, claim.key.endsWith('_change'))}</dd><small>[{claim.evidence_id}]</small></div>)}
    </dl>}
    {answer.charts.map((chart) => <AssistantChart key={chart.evidence_id} chart={chart} />)}
    {answer.sql_result && <SqlRows result={answer.sql_result} />}
    {answer.semantic_verification && <details className="chart-data assistant-notes"><summary>Verification and observations</summary>
      <p>{answer.semantic_verification.proposal === 'matched' ? 'The proposed query matched the verified calculation.' :
        'The analyst used the verified calculation from the question’s approved metrics and scope.'}</p>
      <ul>{answer.semantic_verification.observations.map((item) => <li key={item}>{item}</li>)}</ul>
      {answer.semantic_verification.hypotheses.length > 0 && <><h3>Business hypotheses</h3>
        <ul>{answer.semantic_verification.hypotheses.map((item) => <li key={item}>{item}</li>)}</ul></>}
    </details>}
    {answer.ranked_contributions.length > 0 && <details className="chart-data"><summary>Ranked contributions</summary>
      <div className="table-scroll"><table><thead><tr><th>Contributor</th><th>Dimension</th><th>Value</th><th>Evidence</th></tr></thead>
        <tbody>{answer.ranked_contributions.map((row) => <tr key={`${row.evidence_id}-${row.label}`}><th scope="row">{row.label}</th>
          <td>{labelize(row.dimension)}</td><td>{format(row.unit, row.value)}</td><td>{row.evidence_id}</td></tr>)}</tbody></table></div></details>}
    {answer.evidence.map((evidence) => <EvidencePanel key={evidence.id} evidence={evidence}
      filterFallback={answer.sql_result ? 'See the SQL predicates' : undefined}
      title={answer.sql_result ? `[${evidence.id}] Generated SQL and evidence` : `[${evidence.id}] ${labelize(evidence.metric_name)} evidence and SQL`} />)}
    {answer.suggested_followups.length > 0 && <section className="assistant-notes"><h3>Suggested follow-up</h3>
      <ul>{answer.suggested_followups.map((text) => <li key={text}>{text}</li>)}</ul></section>}
    <details className="chart-data assistant-notes"><summary>Analytical limitations</summary><ul>{answer.limitations.map((text) => <li key={text}>{text}</li>)}</ul></details>
  </div>
}

type Conversation = { id: number; question: string; answer?: Answer; updates: ToolUpdate[]; error?: string; cancelled?: boolean }

export default function AnalystPage() {
  const status = useAiStatus()
  const [question, setQuestion] = useState('')
  const [mode, setMode] = useState<QueryMode>()
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [running, setRunning] = useState(false)
  const inflight = useRef<AbortController | null>(null)
  const nextId = useRef(1)
  const input = useRef<HTMLTextAreaElement>(null)
  useEffect(() => () => inflight.current?.abort(), [])

  const hosted = status.data?.state === 'configured'
  const verified = Boolean(status.data?.verified)
  const ready = verified || status.data?.state === 'ready' || hosted
  const queryMode = mode ?? (verified ? 'verified' : 'auto')
  const statusText = status.data?.state === 'ready' ? 'Deterministic mock' : status.data?.state === 'configured'
    ? `${hostedNames[status.data.provider]} configured` : verified ? 'Verified analysis available' : 'Analyst unavailable'

  async function submit(event: FormEvent) {
    event.preventDefault()
    const prompt = question.trim()
    if (!prompt || !ready || inflight.current) return
    const controller = new AbortController()
    inflight.current = controller
    const id = nextId.current++
    const history: ChatMessage[] = conversations.slice(-5).flatMap((entry) => [
      { role: 'user' as const, content: entry.question },
      ...(entry.answer ? [{ role: 'assistant' as const, content: entry.answer.executive_summary.slice(0, 1000) }] : []),
    ])
    setConversations((entries) => [...entries.slice(-11), { id, question: prompt, updates: [] }])
    setQuestion('')
    setRunning(true)
    const update = (change: (entry: Conversation) => Conversation) => setConversations((entries) => entries.map((entry) => entry.id === id ? change(entry) : entry))
    try {
      const answer = await askAnalyst(prompt, history, controller.signal, (progress) => {
        update((entry) => ({ ...entry, updates: [...entry.updates, progress] }))
      }, queryMode)
      update((entry) => ({ ...entry, answer }))
    } catch (error) {
      update((entry) => controller.signal.aborted ? { ...entry, cancelled: true } : {
        ...entry, error: error instanceof Error && error.name !== 'TypeError' ? error.message : 'The analyst connection failed. Try again.',
      })
    } finally {
      inflight.current = null
      setRunning(false)
    }
  }

  return <>
    <PageHeading title="AI analyst" description="Ask business questions about the synthetic demonstration data."
      action={status.data && <span className={`assistant-provider change ${ready ? 'positive' : 'neutral'}`}><Database size={14} aria-hidden="true" />{statusText}</span>} />
    {status.isPending && <Skeleton compact label="Checking analyst configuration" />}
    {status.isError && <ErrorState error={status.error} retry={() => void status.refetch()} />}
    {status.data && !ready && <div className="notice" role="status">Ask your workspace administrator to configure an AI provider. The dashboard analytics are available.</div>}
    {ready && <section className="panel assistant-workspace" aria-label="Analyst conversation">
      <div className="assistant-top"><span className="assistant-icon"><Sparkles size={21} aria-hidden="true" /></span><div>
        <h2>Retail conversation</h2><p>{queryMode === 'verified' ? 'Verified analysis uses approved calculations and makes no model calls.' :
          status.data?.provider === 'mock' ? 'Mock mode uses deterministic rules with live retail data and makes no model calls.' :
          'Answers cite results from read-only analytics tools.'}</p></div></div>
      {conversations.length === 0 && <div className="assistant-suggestions"><h3>Try a business question</h3>
        {(queryMode === 'verified' ? verifiedSuggestions : suggestions).map((text) => <button key={text} type="button" onClick={() => { setQuestion(text); input.current?.focus() }}><MessageCircle size={16} aria-hidden="true" />{text}</button>)}</div>}
      <ol className="assistant-thread" aria-label="Conversation history">
        {conversations.map((entry) => <li key={entry.id}>
          <div className="assistant-question"><span>You</span><p>{entry.question}</p></div>
          {entry.updates.length > 0 && <details className="assistant-tools" open={!entry.answer && !entry.error && !entry.cancelled}>
            <summary>Tool activity</summary><ul aria-live="polite">{entry.updates.map((tool, index) => <li key={index}>
              <span>{toolNames[tool.name] ?? labelize(tool.name)}</span> <strong>{labelize(tool.state)}</strong>{tool.elapsed_ms !== null && <small> · {tool.elapsed_ms} ms</small>}
            </li>)}</ul></details>}
          {entry.answer && <AnswerView answer={entry.answer} />}
          {entry.error && <div className="state-error assistant-error" role="alert">{entry.error}</div>}
          {entry.cancelled && <p className="muted" role="status">Analysis cancelled.</p>}
        </li>)}
      </ol>
      <form onSubmit={submit} className="assistant-form"><label htmlFor="analyst-question">Business question</label>
        <textarea ref={input} id="analyst-question" rows={3} maxLength={2000} placeholder="Ask about revenue, profitability, or unusual activity…" value={question} onChange={(event) => setQuestion(event.target.value)} />
        <div>{(verified || status.data?.text_to_sql) && <label className="query-mode">Query mode
          <select value={queryMode} onChange={(event) => setMode(event.target.value as QueryMode)} disabled={running}>
            {verified ? <option value="verified">Verified analysis</option> : <option value="auto">Automatic</option>}
            {verified && hosted && <option value="assisted">AI-assisted analytics</option>}
            {status.data?.text_to_sql && <option value="sql">{verified ? 'AI-assisted SQL' : 'Validated SQL'}</option>}
          </select>
        </label>}{running && <span role="status" className="muted">Analyzing…</span>}{running
          ? <button type="button" className="button" onClick={() => inflight.current?.abort()}><Square size={15} aria-hidden="true" /> Cancel analysis</button>
          : <button type="submit" className="button button-primary" disabled={!question.trim()}><Send size={15} aria-hidden="true" /> Ask analyst</button>}</div>
      </form>
    </section>}
  </>
}
