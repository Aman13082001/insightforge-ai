import { CircleDollarSign, Percent, ReceiptText, ShoppingBag, TrendingUp, Wallet } from 'lucide-react'
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { UseQueryResult } from '@tanstack/react-query'
import type { Breakdown, Change, Comparison, Contributor, DecimalValue, Metric, Trends } from '../api/types'
import { axisValue, dateLabel, metricNames, metricValue, signedMetric, signedPercent } from '../lib/format'
import { Empty, ErrorState, Panel, Skeleton } from './State'

const kpiIcons = { revenue: CircleDollarSign, total_cost: Wallet, gross_profit: TrendingUp, gross_profit_margin: Percent,
  completed_order_count: ShoppingBag, average_order_value: ReceiptText }
export const overviewMetrics = ['revenue', 'total_cost', 'gross_profit', 'gross_profit_margin', 'completed_order_count', 'average_order_value'] as const

function tone(value: DecimalValue, invert = false) {
  return value === null || Number(value) === 0 ? 'neutral' : (Number(value) > 0) !== invert ? 'positive' : 'negative'
}

export function Delta({ change, metric, percent = true }: { change: Change | null; metric: Metric; percent?: boolean }) {
  if (!change) return <span className="change neutral">—</span>
  const value = percent ? change.percentage_change : change.absolute_change
  const fallback = change.percentage_status === 'zero_baseline' ? 'No baseline' : 'Unavailable'
  return <span className={`change ${tone(value, metric === 'total_cost')}`}>
    {percent ? value === null ? fallback : signedPercent(value) : signedMetric(metric, value)}
  </span>
}

export function KpiGrid({ comparison, metrics = overviewMetrics }: { comparison: Comparison; metrics?: readonly Metric[] }) {
  return <div className={`kpi-grid${metrics.length <= 4 ? ' kpi-grid-compact' : ''}`}>
    {metrics.map((metric) => {
      const Icon = kpiIcons[metric as keyof typeof kpiIcons] ?? Percent
      return <article key={metric} className="kpi-card" aria-label={metricNames[metric]}>
        <div className="kpi-label"><span className="kpi-icon"><Icon size={16} aria-hidden="true" /></span>{metricNames[metric]}</div>
        <strong className="kpi-value">{metricValue(metric, comparison.current.metrics[metric])}</strong>
        <div className="kpi-context"><Delta change={comparison.changes[metric]} metric={metric} /> <span>vs. prior</span></div>
      </article>
    })}
  </div>
}

export type Series = { data: Trends; label: string; color: string; value?: 'observed' | 'expected'; dashed?: boolean }
type TrendRow = { date: string; entries: Record<string, DecimalValue> } & Record<string, unknown>

export function TrendChart({ series, metric, name }: { series: Series[]; metric: Metric; name: string }) {
  const dates = new Map<string, TrendRow>()
  series.forEach((line, index) => line.data.points.forEach((point) => {
    const date = point.period.start_date
    const row = dates.get(date) ?? { date, entries: {} }
    const value = point[line.value ?? 'observed']
    row.entries[`v${index}`] = value
    row[`v${index}`] = value === null ? null : Number(value)
    dates.set(date, row)
  }))
  const rows = [...dates.values()].sort((a, b) => a.date.localeCompare(b.date))
  if (!rows.some((row) => Object.values(row.entries).some((value) => value !== null))) {
    return <Empty description="No values are available for this metric and period." />
  }
  const grain = series[0].data.grain
  function tick(value: string) { return dateLabel(value, grain === 'month' ? 'month' : 'short') }
  return <>
    <div className="chart-frame" role="group" aria-label={name}>
      <ResponsiveContainer width="100%" height="100%" minWidth={0}>
        <LineChart data={rows} accessibilityLayer margin={{ top: 12, right: 12, bottom: 2, left: 0 }}>
          <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 5" />
          <XAxis dataKey="date" interval="preserveStartEnd" minTickGap={25} tickMargin={12} tickFormatter={tick} stroke="var(--muted)" axisLine={false} tickLine={false} fontSize={12} />
          <YAxis tickFormatter={(value: number) => axisValue(metric, value)} width={62} stroke="var(--muted)" axisLine={false} tickLine={false} fontSize={12} />
          <Tooltip cursor={{ stroke: 'var(--line-strong)' }} content={({ active, payload }) => {
            const row = payload?.[0]?.payload as TrendRow | undefined
            return active && row ? <div className="chart-tooltip"><strong>{tick(row.date)}</strong>
              {series.map((line, index) => <div key={line.label}><span>{line.label}</span><b>{metricValue(metric, row.entries[`v${index}`] ?? null)}</b></div>)}</div> : null
          }} />
          {series.map((line, index) => <Line key={line.label} type="linear" dataKey={`v${index}`} name={line.label}
            stroke={line.color} strokeWidth={2.45} strokeDasharray={line.dashed ? '6 5' : undefined}
            dot={rows.length === 1 ? { r: 4 } : false} activeDot={{ r: 4 }} connectNulls={false} isAnimationActive={false} />)}
        </LineChart>
      </ResponsiveContainer>
    </div>
    <div className="chart-footer"><ul className="legend" aria-label="Series">
      {series.map((line) => <li key={line.label}><span style={{ backgroundColor: line.color }} />{line.label}</li>)}
    </ul><details className="chart-data"><summary>View data</summary><div className="table-scroll"><table>
      <caption className="sr-only">{name}</caption><thead><tr><th>Period</th>{series.map((line) => <th key={line.label}>{line.label}</th>)}</tr></thead>
      <tbody>{rows.map((row) => <tr key={row.date}><th scope="row">{tick(row.date)}</th>{series.map((line, index) => <td key={line.label}>{metricValue(metric, row.entries[`v${index}`] ?? null)}</td>)}</tr>)}</tbody>
    </table></div></details></div>
  </>
}

export function TrendPanel({ title, subtitle, queries, lines, metric }: {
  title: string; subtitle?: string; queries: UseQueryResult<Trends, Error>[]
  lines: { label: string; color: string }[]; metric: Metric
}) {
  const failure = queries.find((query) => query.isError)
  return <Panel title={title} subtitle={subtitle}>
    {failure ? <ErrorState error={failure.error} retry={() => void queries.forEach((query) => query.isError && query.refetch())} />
      : queries.some((query) => query.isPending) ? <Skeleton label={`Loading ${title.toLowerCase()}`} />
        : <TrendChart name={title} metric={metric} series={queries.flatMap((query, index) => query.data ? [{ data: query.data, ...lines[index] }] : [])} />}
  </Panel>
}

function rowName(row: Contributor) { return row.current_label ?? row.previous_label ?? row.key }

export function PerformanceBars({ data }: { data: Breakdown }) {
  const rows = [...data.positive_contributors, ...data.negative_contributors]
    .sort((left, right) => Number(right.current) - Number(left.current)).slice(0, 6)
  const highest = Math.max(...rows.map((row) => Math.abs(Number(row.current))), 1)
  if (rows.length === 0) return <Empty description="No performance values are available for these filters." />
  return <ul className="performance-bars">
    {rows.map((row) => <li key={row.key}>
      <div><span>{rowName(row)}</span><strong>{metricValue(data.metric, row.current)}</strong></div>
      <span className="bar-track" aria-hidden="true"><span style={{ width: `${Math.abs(Number(row.current)) / highest * 100}%` }} /></span>
    </li>)}
  </ul>
}

export function PerformancePanel({ title, subtitle, query }: { title: string; subtitle?: string; query: UseQueryResult<Breakdown, Error> }) {
  return <Panel title={title} subtitle={subtitle}>
    {query.isPending ? <Skeleton compact label={`Loading ${title.toLowerCase()}`} />
      : query.isError ? <ErrorState error={query.error} retry={() => void query.refetch()} />
        : <PerformanceBars data={query.data} />}
  </Panel>
}

function RankingTable({ rows, metric, label }: { rows: Contributor[]; metric: Metric; label: string }) {
  if (rows.length === 0) return <p className="rank-empty">No {label.toLowerCase()} in this comparison.</p>
  return <div className="table-scroll"><table className="ranking-table"><caption className="sr-only">{label}</caption>
    <thead><tr><th>Contributor</th><th>Current</th><th>Previous</th><th>Change</th><th>Change %</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.key}><th scope="row">{rowName(row)}
      {row.current_label === null && <small>Previous period only</small>}
      {row.previous_label === null && <small>Current period only</small>}
      </th><td>{metricValue(metric, row.current)}</td><td>{metricValue(metric, row.previous)}</td>
      <td><Delta change={row.change} metric={metric} percent={false} /></td><td><Delta change={row.change} metric={metric} /></td></tr>)}</tbody>
  </table></div>
}

export function Rankings({ data }: { data: Breakdown }) {
  if (data.group_count === 0) return <Empty description="No groups matched these dates and filters." />
  return <div className="rankings">
    <section><h3>Largest increases</h3><RankingTable rows={data.positive_contributors} metric={data.metric} label="Increases" /></section>
    <section><h3>Largest decreases</h3><RankingTable rows={data.negative_contributors} metric={data.metric} label="Decreases" /></section>
    {(data.unchanged_count > 0 || data.undefined_count > 0) && <p className="muted">{data.unchanged_count} unchanged · {data.undefined_count} undefined</p>}
  </div>
}
