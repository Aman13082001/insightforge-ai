import { CircleAlert, Database, RefreshCw } from 'lucide-react'
import type { ReactNode } from 'react'
import { useOptions } from '../api/analytics'
import type { Comparison, Options, Selection } from '../api/types'
import { defaults } from '../lib/format'

export function PageHeading({ title, description, action }: { title: string; description: string; action?: ReactNode }) {
  return <div className="page-heading"><div><h1>{title}</h1><p>{description}</p></div>{action}</div>
}

export function Panel({ title, subtitle, action, children, className = '' }: {
  title: string; subtitle?: string; action?: ReactNode; children: ReactNode; className?: string
}) {
  return <section className={`panel ${className}`}><header className="panel-heading"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{action}</header>{children}</section>
}

export function Skeleton({ label = 'Loading analytics', compact = false }: { label?: string; compact?: boolean }) {
  return <div role="status" aria-label={label} className={`skeleton ${compact ? 'skeleton-compact' : ''}`}>
    <span className="sr-only">{label}</span><span /><span /><span /><span />
  </div>
}

export function Empty({ title = 'No matching data', description }: { title?: string; description: string }) {
  return <div className="state-message"><Database size={23} aria-hidden="true" /><strong>{title}</strong><p>{description}</p></div>
}

export function ErrorState({ error, retry }: { error: Error | null; retry: () => void }) {
  return <div className="state-message state-error" role="alert"><CircleAlert size={24} aria-hidden="true" />
    <strong>Unable to load this data</strong><p>{error?.message ?? 'The analytics service is unavailable.'}</p>
    <button className="button" onClick={retry}><RefreshCw size={15} aria-hidden="true" /> Try again</button>
  </div>
}

export function AnalyticsGate({ children }: { children: (options: Options, initial: Selection) => ReactNode }) {
  const data = useOptions()
  if (data.isPending) return <Skeleton label="Loading data coverage" />
  if (data.isError) return <ErrorState error={data.error} retry={() => void data.refetch()} />
  const initial = defaults(data.data)
  return initial ? children(data.data, initial) : <Empty title="No order history" description="There are no recorded orders available for analytics." />
}

export function CoverageNote({ comparison }: { comparison: Comparison }) {
  const scopes = [comparison.current, comparison.previous]
  const messages = []
  if (scopes.some((scope) => scope.coverage !== 'covered')) messages.push('At least one period has incomplete or unavailable source coverage.')
  if (comparison.current.matching_sales === false) messages.push('No completed sales matched the current selection.')
  if (!comparison.equal_period_lengths) messages.push(`The periods contain ${comparison.current.days} and ${comparison.previous.days} days. Totals use their original time periods.`)
  if (comparison.overlap_days) messages.push(`${comparison.overlap_days} shared dates appear in both periods.`)
  return messages.length ? <div className="notice">{messages.join(' ')}</div> : null
}
