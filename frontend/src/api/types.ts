export type DecimalValue = string | number | null
export type Period = { start_date: string; end_date: string }
export type Filters = { region?: string; category?: string; segment?: string; product_id?: number }
export type Selection = { current: Period; previous: Period; filters: Filters }
export type Metric = 'revenue' | 'total_cost' | 'gross_profit' | 'gross_profit_margin' | 'average_order_value'
  | 'completed_order_count' | 'units_sold' | 'unique_purchasing_customers' | 'weighted_average_selling_price'
  | 'weighted_average_discount'
export type Dimension = 'region' | 'product' | 'category' | 'segment' | 'month'
export type Grain = 'day' | 'week' | 'month'
export type Coverage = 'covered' | 'partial' | 'outside' | 'no_source_data' | 'no_bucket_orders'

export type Options = {
  first_order_date: string | null
  last_order_date: string | null
  regions: string[]
  categories: string[]
  segments: string[]
}

export type Evidence = {
  metric_name: string
  numerical_evidence: Record<string, DecimalValue>
  periods: { current: Period; previous: Period | null }
  applied_filters: Filters
  calculation_method: string
  limitations: string[]
  query_provenance: { source: string; sql: string; parameters: Record<string, string | number> }[]
}

export type PeriodKpis = {
  period: Period
  days: number
  coverage: Coverage
  matching_sales: boolean | null
  metrics: Record<Metric, DecimalValue>
}
export type Change = {
  absolute_change: DecimalValue
  percentage_change: DecimalValue
  percentage_status: 'calculated' | 'zero_baseline' | 'missing_or_undefined'
}
export type Comparison = {
  current: PeriodKpis
  previous: PeriodKpis
  changes: Record<Metric, Change>
  equal_period_lengths: boolean
  overlap_days: number
  evidence: Evidence
}

export type Contributor = {
  key: string
  current_label: string | null
  previous_label: string | null
  current: DecimalValue
  previous: DecimalValue
  change: Change | null
}
export type Breakdown = {
  dimension: Dimension
  metric: Metric
  rank_by: 'value' | 'absolute_change'
  positive_contributors: Contributor[]
  negative_contributors: Contributor[]
  group_count: number
  unchanged_count: number
  undefined_count: number
  evidence: Evidence
}

export type TrendPoint = {
  period: Period
  coverage: Coverage
  observed: DecimalValue
  expected: DecimalValue
  deviation: DecimalValue
  median_absolute_deviation: DecimalValue
  modified_z_score: DecimalValue
  baseline_period: Period | null
  baseline_count: number
  status: 'evaluated' | 'insufficient_history' | 'zero_dispersion' | 'partial_or_missing' | 'undefined_metric'
  is_anomaly: boolean
}
export type Trends = { grain: Grain; metric: Metric; threshold: string; points: TrendPoint[]; anomalies: Evidence[]; evidence: Evidence }

export type Components = Record<string, string> & { rounding_residual: string }
export type ProductContribution = {
  product_id: number; sku: string; status: 'shared' | 'launched' | 'discontinued' | 'current_only' | 'previous_only'
  available_from: string; discontinued_on: string | null; current_quantity: number; previous_quantity: number
  current_effective_price: string | null; previous_effective_price: string | null
  revenue_change: string; gross_profit_change: string
  revenue: Components; profit: Components; selling_price_detail: Components
}
export type Decomposition = {
  revenue_change: string; total_cost_change: string; gross_profit_change: string
  revenue: Components; profit: Components; selling_price_detail: Components
  product_count: number; products: ProductContribution[]
  revenue_evidence: Evidence; profit_evidence: Evidence
}
export type Catalog = {
  launches_current: number; launches_previous: number; discontinuations_current: number; discontinuations_previous: number
  events: { product_id: number; sku: string; event_date: string; kind: 'launch' | 'discontinuation'; in_current: boolean; in_previous: boolean }[]
  evidence: Evidence
}
export type Investigation = {
  comparison: Comparison; decomposition: Decomposition | null; breakdowns: Record<Dimension, Breakdown>
  trends: Trends; catalog_events: Catalog; limitations: string[]
}
