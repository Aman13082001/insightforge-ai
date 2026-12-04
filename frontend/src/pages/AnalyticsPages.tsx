import { useQueries, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { investigationKey, trendOptions, useBreakdown, useComparison, useInvestigation } from '../api/analytics'
import type { Dimension, Metric, Options, Selection } from '../api/types'
import { KpiGrid, Rankings, TrendPanel } from '../components/Charts'
import { EvidencePanel } from '../components/Evidence'
import { PeriodPopover, SelectControl } from '../components/PeriodControls'
import { CoverageNote, Empty, ErrorState, PageHeading, Panel, Skeleton } from '../components/State'
import { currency, metricNames, periodLabel, signedMetric, signedPercent } from '../lib/format'

const dimensions: { value: Dimension; label: string }[] = [
  { value: 'region', label: 'Region' }, { value: 'product', label: 'Product' },
  { value: 'category', label: 'Category' }, { value: 'segment', label: 'Customer segment' },
]

function Contributors({ selection, profit = false }: { selection: Selection; profit?: boolean }) {
  const [dimension, setDimension] = useState<Dimension>('region')
  const [metric, setMetric] = useState<Metric>(profit ? 'gross_profit' : 'revenue')
  const query = useBreakdown(selection, dimension, metric)
  const metrics: Metric[] = ['gross_profit', 'total_cost', 'gross_profit_margin', 'weighted_average_discount']
  return <Panel title={profit ? 'Profit contributors' : 'Revenue breakdown'} subtitle="Ranked by change versus the previous period"
    action={<div className="panel-controls">
      <SelectControl label="Group by" value={dimension} choices={dimensions} onChange={(value) => setDimension(value as Dimension)} />
      {profit && <SelectControl label="Rank by" value={metric} choices={metrics.map((value) => ({ value, label: metricNames[value] }))}
        onChange={(value) => setMetric(value as Metric)} />}
    </div>}>
    {query.isPending ? <Skeleton compact label="Loading contributors" />
      : query.isError ? <ErrorState error={query.error} retry={() => void query.refetch()} />
        : <><Rankings data={query.data} /><EvidencePanel evidence={query.data.evidence} /></>}
  </Panel>
}

function DiscountImpact({ selection }: { selection: Selection }) {
  const [active, setActive] = useState(false)
  const client = useQueryClient()
  const query = useInvestigation(active ? selection : null)
  function cancel() {
    void client.cancelQueries({ queryKey: investigationKey(selection), exact: true })
    setActive(false)
  }
  const result = query.data?.decomposition
  return <Panel title="Discount impact" subtitle="The realized discount contribution within the selling-price change">
    {!active ? <div className="panel-action"><button className="button" onClick={() => setActive(true)}>Calculate discount impact</button></div>
      : query.isPending ? <><Skeleton compact label="Calculating discount impact" />
        <div className="panel-action"><button className="button" onClick={cancel}>Cancel calculation</button></div></>
        : query.isError ? <ErrorState error={query.error} retry={() => void query.refetch()} />
          : !result ? <Empty description="Both periods need source coverage for the selling-price decomposition." />
            : <><dl className="impact-grid">
              <div><dt>List-price effect</dt><dd>{currency(result.selling_price_detail.list_price_effect)}</dd></div>
              <div><dt>Discount effect</dt><dd>{currency(result.selling_price_detail.discount_effect)}</dd></div>
              <div><dt>Rounding residual</dt><dd>{currency(result.selling_price_detail.rounding_residual)}</dd></div>
              <div><dt>Selling-price effect</dt><dd>{currency(result.profit.selling_price_effect)}</dd></div>
            </dl><EvidencePanel evidence={result.profit_evidence} title="Discount calculation evidence" /></>}
  </Panel>
}

export function AnalyticsPage({ options, initial, profit = false }: { options: Options; initial: Selection; profit?: boolean }) {
  const [selection, setSelection] = useState(initial)
  const comparison = useComparison(selection)
  const requested: Metric[] = profit ? ['gross_profit', 'total_cost', 'gross_profit_margin', 'weighted_average_discount'] : ['revenue']
  const trends = useQueries({ queries: requested.map((metric) => trendOptions(selection.current, selection.filters, metric)) })
  const metrics: Metric[] = profit ? ['gross_profit', 'gross_profit_margin', 'total_cost', 'weighted_average_discount']
    : ['revenue', 'completed_order_count', 'average_order_value', 'weighted_average_selling_price']
  const revenueChange = comparison.data?.changes.revenue
  return <>
    <PageHeading title={profit ? 'Profit analytics' : 'Revenue analytics'}
      description={profit ? 'Review gross margin, cost, and the effects recorded in selling prices.' : 'Compare sales across periods and review the strongest regional and product changes.'}
      action={<PeriodPopover selection={selection} options={options} apply={setSelection} />} />
    <div className="period-context"><span>Compared with {periodLabel(selection.previous)}</span>
      {!profit && revenueChange && revenueChange.absolute_change !== null && <span className="filter-count">
        Revenue change {signedMetric('revenue', revenueChange.absolute_change)}
        {revenueChange.percentage_change === null ? '' : ` (${signedPercent(revenueChange.percentage_change)})`}
      </span>}
      {Object.keys(selection.filters).length > 0 && <span className="filter-count">{Object.keys(selection.filters).length} filters applied</span>}</div>
    {comparison.isPending ? <Skeleton compact label="Loading period comparison" /> : comparison.isError
      ? <ErrorState error={comparison.error} retry={() => void comparison.refetch()} />
      : <><KpiGrid comparison={comparison.data} metrics={metrics} /><CoverageNote comparison={comparison.data} /></>}
    {profit ? <>
      <div className="dashboard-grid dashboard-wide">
        <TrendPanel title="Gross profit and cost" subtitle="Monthly completed sales" queries={trends.slice(0, 2)} metric="gross_profit"
          lines={[{ label: 'Gross profit', color: 'var(--mint)' }, { label: 'Cost', color: 'var(--gold)' }]} />
        <TrendPanel title="Gross margin" subtitle="Gross profit as a share of revenue" queries={[trends[2]]} metric="gross_profit_margin"
          lines={[{ label: 'Gross margin', color: 'var(--blue)' }]} />
      </div>
      <div className="dashboard-grid dashboard-equal">
        <TrendPanel title="Weighted discount" subtitle="Monthly discount rate weighted by units" queries={[trends[3]]} metric="weighted_average_discount"
          lines={[{ label: 'Weighted discount', color: 'var(--blue)' }]} />
        <DiscountImpact selection={selection} key={JSON.stringify(selection)} />
      </div>
    </> : <TrendPanel title="Revenue trend" subtitle="Monthly realized selling revenue" queries={trends} metric="revenue"
      lines={[{ label: 'Revenue', color: 'var(--blue)' }]} />}
    <Contributors selection={selection} profit={profit} />
    {comparison.data && <EvidencePanel evidence={comparison.data.evidence} title="Period comparison evidence" />}
  </>
}
