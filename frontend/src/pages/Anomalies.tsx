import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { trendOptions } from '../api/analytics'
import type { Grain, Metric, Options, Selection, Trends } from '../api/types'
import { TrendChart } from '../components/Charts'
import { EvidencePanel } from '../components/Evidence'
import { PeriodPopover, SelectControl } from '../components/PeriodControls'
import { Empty, ErrorState, PageHeading, Panel, Skeleton } from '../components/State'
import { dateLabel, metricNames, metricValue, periodLabel, signedMetric } from '../lib/format'

const metrics = Object.entries(metricNames).map(([value, label]) => ({ value, label }))
const grains = [{ value: 'month', label: 'Monthly' }, { value: 'week', label: 'Weekly' }, { value: 'day', label: 'Daily' }]
const thresholds = [{ value: '2.5', label: '2.5' }, { value: '3.5', label: '3.5' }, { value: '5', label: '5.0' }]
const sorts = [{ value: 'score', label: 'Largest absolute score' }, { value: 'newest', label: 'Most recent' }]

function AnomalyDetails({ data, sort }: { data: Trends; sort: string }) {
  const anomalies = data.points.filter((point) => point.is_anomaly).sort((a, b) => sort === 'newest'
    ? b.period.start_date.localeCompare(a.period.start_date)
    : Math.abs(Number(b.modified_z_score)) - Math.abs(Number(a.modified_z_score)) || b.period.start_date.localeCompare(a.period.start_date))
  if (!anomalies.length) return <Empty title="No anomalies flagged" description="The selected threshold produced no flags. Try another metric, filter, or period." />
  return <div className="anomaly-list">{anomalies.map((point) => {
    const evidence = data.anomalies.find((item) => item.periods.current.start_date === point.period.start_date)
    return <article className="anomaly-row" key={point.period.start_date}>
      <header><div><h3>{data.grain === 'month' ? dateLabel(point.period.start_date, 'month') : periodLabel(point.period)}</h3>
        <p>{point.baseline_period ? `Baseline ${periodLabel(point.baseline_period)} · ${point.baseline_count} buckets` : 'Baseline unavailable'}</p></div>
        <span className={`change ${Number(point.deviation) >= 0 ? 'positive' : 'negative'}`}>{Number(point.deviation) >= 0 ? 'Above baseline' : 'Below baseline'}</span></header>
      <dl className="impact-grid"><div><dt>Observed</dt><dd>{metricValue(data.metric, point.observed)}</dd></div>
        <div><dt>Expected</dt><dd>{metricValue(data.metric, point.expected)}</dd></div><div><dt>Deviation</dt><dd>{signedMetric(data.metric, point.deviation)}</dd></div>
        <div><dt>Modified z-score</dt><dd>{point.modified_z_score ?? '—'}</dd></div></dl>
      {evidence && <EvidencePanel evidence={evidence} title="Anomaly evidence and limitations" />}
    </article>
  })}</div>
}

export function AnomalyPage({ options, initial }: { options: Options; initial: Selection }) {
  const [selection, setSelection] = useState(initial)
  const [metric, setMetric] = useState<Metric>('revenue')
  const [grain, setGrain] = useState<Grain>('month')
  const [threshold, setThreshold] = useState('3.5')
  const [sort, setSort] = useState('score')
  const query = useQuery(trendOptions(selection.current, selection.filters, metric, grain, threshold))
  return <>
    <PageHeading title="Anomaly monitor" description="Review unusual observations against a rolling historical baseline."
      action={<PeriodPopover options={options} selection={selection} apply={setSelection} single />} />
    <Panel title="Detection settings" subtitle="Choose the metric, time bucket, and modified z-score threshold.">
      <div className="filter-grid panel-fields">
        <SelectControl label="Metric" value={metric} choices={metrics} onChange={(value) => setMetric(value as Metric)} />
        <SelectControl label="Time bucket" value={grain} choices={grains} onChange={(value) => setGrain(value as Grain)} />
        <SelectControl label="Threshold" value={threshold} choices={thresholds} onChange={setThreshold} />
      </div>
    </Panel>
    {query.isPending ? <Skeleton label="Loading anomalies" /> : query.isError ? <ErrorState error={query.error} retry={() => void query.refetch()} /> : <>
      <Panel title="Observed versus expected" subtitle={`${metricNames[metric]} against the median of earlier eligible buckets`}>
        <TrendChart metric={metric} name="Observed and expected time series" series={[
          { data: query.data, label: 'Observed', color: 'var(--blue)' },
          { data: query.data, label: 'Expected', color: 'var(--gold)', value: 'expected', dashed: true },
        ]} /><EvidencePanel evidence={query.data.evidence} title="Baseline method and limitations" />
      </Panel>
      <Panel title="Flagged observations" subtitle={`${query.data.anomalies.length} flagged · ${query.data.points.filter((point) => point.status === 'evaluated').length} evaluated buckets`}
        action={<SelectControl label="Sort by" value={sort} choices={sorts} onChange={setSort} />}>
        <AnomalyDetails data={query.data} sort={sort} />
      </Panel>
    </>}
  </>
}
