import { ChartNoAxesCombined, CircleDollarSign, Footprints } from 'lucide-react'
import { useQueries } from '@tanstack/react-query'
import { useState } from 'react'
import { trendOptions, useBreakdown, useComparison } from '../api/analytics'
import type { Comparison, Options, Selection } from '../api/types'
import { KpiGrid, PerformancePanel, TrendPanel } from '../components/Charts'
import { EvidencePanel } from '../components/Evidence'
import { PeriodPopover } from '../components/PeriodControls'
import { CoverageNote, Empty, ErrorState, PageHeading, Panel, Skeleton } from '../components/State'
import { metricValue, periodLabel, signedMetric, signedPercent } from '../lib/format'

function Findings({ comparison }: { comparison: Comparison }) {
  const { changes, current } = comparison
  const findings = [
    { icon: CircleDollarSign, label: 'Revenue change', metric: 'revenue', body: changes.revenue.absolute_change === null
      ? 'The selected periods have no comparable revenue values.'
      : `${signedMetric('revenue', changes.revenue.absolute_change)} in revenue${changes.revenue.percentage_change === null ? '' : ` (${signedPercent(changes.revenue.percentage_change)})`} versus the previous period.` },
    { icon: ChartNoAxesCombined, label: 'Gross margin', metric: 'gross_profit_margin', body: changes.gross_profit_margin.absolute_change === null
      ? 'Gross margin comparison is unavailable for this selection.'
      : `Current gross margin is ${metricValue('gross_profit_margin', current.metrics.gross_profit_margin)}, ${signedMetric('gross_profit_margin', changes.gross_profit_margin.absolute_change)} versus the previous period.` },
    { icon: Footprints, label: 'Purchasing customers', metric: 'unique_purchasing_customers', body: changes.unique_purchasing_customers.absolute_change === null
      ? 'No comparable purchasing-customer counts are available.'
      : `${metricValue('unique_purchasing_customers', current.metrics.unique_purchasing_customers)} customers placed completed orders (${signedMetric('unique_purchasing_customers', changes.unique_purchasing_customers.absolute_change)} versus prior).` },
  ]
  return <><ul className="findings">{findings.map(({ icon: Icon, label, metric, body }) => <li key={metric}>
    <span className="finding-icon"><Icon size={18} aria-hidden="true" /></span><div><strong>{label}</strong><p>{body}</p></div>
  </li>)}</ul><EvidencePanel evidence={comparison.evidence} title="Comparison evidence" /></>
}

export function Overview({ options, initial }: { options: Options; initial: Selection }) {
  const [selection, setSelection] = useState(initial)
  const compare = useComparison(selection)
  const metrics = ['revenue', 'gross_profit', 'total_cost'] as const
  const trends = useQueries({ queries: metrics.map((metric) => trendOptions(selection.current, selection.filters, metric)) })
  const regions = useBreakdown(selection, 'region', 'revenue', 6, false)
  const categories = useBreakdown(selection, 'category', 'revenue', 6, false)

  return <>
    <PageHeading title="Overview" description="Track retail performance across sales, cost, and profitability."
      action={<PeriodPopover selection={selection} options={options} apply={setSelection} />} />
    <div className="period-context"><span>Compared with {periodLabel(selection.previous)}</span>
      {Object.keys(selection.filters).length > 0 && <span className="filter-count">{Object.keys(selection.filters).length} filters applied</span>}</div>
    {compare.isPending ? <Skeleton compact label="Loading key metrics" /> : compare.isError ? <ErrorState error={compare.error} retry={() => void compare.refetch()} />
      : <><KpiGrid comparison={compare.data} /><CoverageNote comparison={compare.data} /></>}
    <div className="dashboard-grid dashboard-wide">
      <TrendPanel title="Financial performance" subtitle="Monthly revenue, gross profit, and cost" queries={trends} metric="revenue"
        lines={[{ label: 'Revenue', color: 'var(--blue)' }, { label: 'Gross profit', color: 'var(--mint)' }, { label: 'Cost', color: 'var(--gold)' }]} />
      <PerformancePanel title="Revenue by region" subtitle="Completed sales in the selected period" query={regions} />
    </div>
    <div className="dashboard-grid dashboard-equal">
      <PerformancePanel title="Revenue by category" subtitle="Product category performance" query={categories} />
      <Panel title="Business findings" subtitle="Changes across the selected periods">
        {compare.isPending ? <Skeleton compact label="Loading findings" /> : compare.isError ? <ErrorState error={compare.error} retry={() => void compare.refetch()} />
          : compare.data.current.matching_sales === false && compare.data.previous.matching_sales === false
            ? <Empty description="There are no matching sales to compare." /> : <Findings comparison={compare.data} />}
      </Panel>
    </div>
  </>
}
