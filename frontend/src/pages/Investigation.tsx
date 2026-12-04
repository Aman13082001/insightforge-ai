import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { investigationKey, useInvestigation } from '../api/analytics'
import type { Catalog, Investigation, Options, ProductContribution, Selection } from '../api/types'
import { KpiGrid } from '../components/Charts'
import { EvidencePanel } from '../components/Evidence'
import { PeriodForm } from '../components/PeriodControls'
import { CoverageNote, Empty, ErrorState, PageHeading, Panel, Skeleton } from '../components/State'
import { Waterfall } from '../components/Waterfall'
import { currency, dateLabel, labelize } from '../lib/format'

function ProductTable({ products, count }: { products: ProductContribution[]; count: number }) {
  return <Panel title="Product contributions" subtitle={`Showing ${products.length} of ${count} products, ranked by revenue or gross-profit change`}>
    {products.length === 0 ? <Empty description="No product rows matched the selected periods." /> : <div className="table-scroll"><table>
      <caption className="sr-only">Product contributions to revenue and gross profit</caption>
      <thead><tr><th>Product</th><th>Sales presence</th><th>Previous units</th><th>Current units</th><th>Revenue change</th><th>Profit change</th></tr></thead>
      <tbody>{products.map((product) => <tr key={product.product_id}><th scope="row">{product.sku}<small>ID {product.product_id}</small></th>
        <td>{labelize(product.status)}</td><td>{product.previous_quantity}</td><td>{product.current_quantity}</td>
        <td>{currency(product.revenue_change)}</td><td>{currency(product.gross_profit_change)}</td></tr>)}</tbody>
    </table></div>}
  </Panel>
}

function CatalogPanel({ data }: { data: Catalog }) {
  return <Panel title="Catalog lifecycle" subtitle="Availability events within the selected periods">
    <dl className="impact-grid">
      <div><dt>Current launches</dt><dd>{data.launches_current}</dd></div><div><dt>Previous launches</dt><dd>{data.launches_previous}</dd></div>
      <div><dt>Current discontinuations</dt><dd>{data.discontinuations_current}</dd></div><div><dt>Previous discontinuations</dt><dd>{data.discontinuations_previous}</dd></div>
    </dl>
    {data.events.length > 0 && <details className="chart-data"><summary>View catalog events</summary><div className="table-scroll"><table>
      <caption className="sr-only">Catalog events</caption><thead><tr><th>SKU</th><th>Event</th><th>Date</th><th>Period</th></tr></thead>
      <tbody>{data.events.map((event) => <tr key={`${event.product_id}-${event.event_date}-${event.kind}`}><th scope="row">{event.sku}</th>
        <td>{labelize(event.kind)}</td><td>{dateLabel(event.event_date)}</td><td>{event.in_current && event.in_previous ? 'Both' : event.in_current ? 'Current' : 'Previous'}</td></tr>)}</tbody>
    </table></div></details>}
    <EvidencePanel evidence={data.evidence} title="Catalog evidence" />
  </Panel>
}

function InvestigationResult({ data }: { data: Investigation }) {
  const { comparison, decomposition: bridge } = data
  return <>
    <KpiGrid comparison={comparison} /><CoverageNote comparison={comparison} />
    {bridge ? <>
      <div className="dashboard-grid dashboard-equal">
        <Waterfall title="Revenue waterfall" previous={comparison.previous.metrics.revenue} current={comparison.current.metrics.revenue}
          change={bridge.revenue_change} components={bridge.revenue} />
        <Waterfall title="Gross profit waterfall" previous={comparison.previous.metrics.gross_profit} current={comparison.current.metrics.gross_profit}
          change={bridge.gross_profit_change} components={bridge.profit} />
      </div>
      <Panel title="Selling-price detail" subtitle="List price and discount reconcile within the selling-price effect">
        <dl className="impact-grid"><div><dt>List-price effect</dt><dd>{currency(bridge.selling_price_detail.list_price_effect)}</dd></div>
          <div><dt>Discount effect</dt><dd>{currency(bridge.selling_price_detail.discount_effect)}</dd></div>
          <div><dt>Rounding residual</dt><dd>{currency(bridge.selling_price_detail.rounding_residual)}</dd></div>
          <div><dt>Selling-price effect</dt><dd>{currency(bridge.profit.selling_price_effect)}</dd></div></dl>
        <EvidencePanel evidence={bridge.revenue_evidence} title="Revenue calculation and SQL" />
        <EvidencePanel evidence={bridge.profit_evidence} title="Gross profit calculation and SQL" />
      </Panel>
      <ProductTable products={bridge.products} count={bridge.product_count} />
    </> : <Empty title="Decomposition unavailable" description="Both periods need source coverage for reconciled financial contributions." />}
    <CatalogPanel data={data.catalog_events} />
    <EvidencePanel evidence={comparison.evidence} title="Period comparison evidence" />
  </>
}

export function InvestigationPage({ options, initial }: { options: Options; initial: Selection }) {
  const [submitted, setSubmitted] = useState<Selection | null>(null)
  const [cancelled, setCancelled] = useState(false)
  const client = useQueryClient()
  const query = useInvestigation(submitted)
  const busy = submitted !== null && query.isFetching
  function reset(showCancelled = false) {
    if (submitted && query.isFetching) void client.cancelQueries({ queryKey: investigationKey(submitted), exact: true })
    setSubmitted(null)
    setCancelled(showCancelled)
  }
  return <>
    <PageHeading title="Investigation" description="Reconcile observed revenue and gross profit changes between two periods." />
    <Panel title="Investigation scope" subtitle="Choose two periods and apply optional sales filters.">
      <PeriodForm initial={initial} options={options} busy={busy} submitLabel="Run investigation"
        onEdit={() => reset()} onApply={(selection) => { setCancelled(false); setSubmitted(selection) }}
        extra={busy && <button className="button" type="button" onClick={() => reset(true)}>Cancel investigation</button>} />
    </Panel>
    {!submitted ? <Empty title={cancelled ? 'Investigation cancelled' : 'Ready to investigate'}
      description="Run an investigation to view financial contributions and supporting evidence." />
      : query.isPending ? <Panel title="Investigating selected periods" subtitle="Calculating the comparison, financial bridges, and supporting evidence.">
        <Skeleton label="Investigation in progress" /></Panel>
        : query.isError ? <ErrorState error={query.error} retry={() => void query.refetch()} />
          : <InvestigationResult data={query.data} />}
  </>
}
