import { ChevronDown, FileSearch } from 'lucide-react'
import type { Evidence } from '../api/types'
import { labelize, periodLabel } from '../lib/format'

export function EvidencePanel({ evidence, title = 'Numerical evidence and SQL', filterFallback = 'All records' }: {
  evidence: Omit<Evidence, 'periods'> & { periods: Evidence['periods'] | null }; title?: string; filterFallback?: string
}) {
  const filters = Object.entries(evidence.applied_filters).filter(([, value]) => value != null)
  return <details className="evidence-panel">
    <summary><FileSearch size={17} aria-hidden="true" />{title}<ChevronDown size={16} className="disclosure-icon" aria-hidden="true" /></summary>
    <div className="evidence-body">
      <dl className="evidence-context"><div><dt>Metric</dt><dd>{labelize(evidence.metric_name)}</dd></div>
        {evidence.periods && <div><dt>Current period</dt><dd>{periodLabel(evidence.periods.current)}</dd></div>}
        {evidence.periods?.previous && <div><dt>Previous or baseline period</dt><dd>{periodLabel(evidence.periods.previous)}</dd></div>}
        <div><dt>Applied filters</dt><dd>{filters.length ? filters.map(([key, value]) => `${labelize(key)} ${value}`).join(' · ') : filterFallback}</dd></div>
      </dl>
      <h3>Numerical evidence</h3><dl className="evidence-values">{Object.entries(evidence.numerical_evidence).map(([key, value]) =>
        <div key={key}><dt>{labelize(key)}</dt><dd>{value ?? 'Unavailable'}</dd></div>)}</dl>
      <h3>Calculation method</h3><p>{evidence.calculation_method}</p>
      <h3>Limitations</h3><ul>{evidence.limitations.map((item) => <li key={item}>{item}</li>)}</ul>
      {evidence.query_provenance.map((query, index) => <details className="sql-detail" key={`${query.source}-${index}`}>
        <summary>{query.source} query {index + 1}<ChevronDown size={15} aria-hidden="true" /></summary>
        <pre tabIndex={0}><code>{query.sql}</code></pre>
        {Object.keys(query.parameters).length > 0 && <><strong>Bound parameters</strong><pre tabIndex={0}><code>{JSON.stringify(query.parameters, null, 2)}</code></pre></>}
      </details>)}
    </div>
  </details>
}
