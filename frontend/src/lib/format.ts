import type { DecimalValue, Metric, Options, Period, Selection } from '../api/types'

export const metricNames: Record<Metric, string> = {
  revenue: 'Revenue', total_cost: 'Cost', gross_profit: 'Gross profit', gross_profit_margin: 'Gross margin',
  average_order_value: 'Average order value', completed_order_count: 'Completed orders', units_sold: 'Units sold',
  unique_purchasing_customers: 'Purchasing customers', weighted_average_selling_price: 'Average selling price',
  weighted_average_discount: 'Weighted discount',
}
const ratioMetrics = new Set<Metric>(['gross_profit_margin', 'weighted_average_discount'])
const countMetrics = new Set<Metric>(['completed_order_count', 'units_sold', 'unique_purchasing_customers'])
const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })
const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 })
const count = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const shortUsd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 1 })

export function cents(value: string | number): bigint {
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(String(value))
  if (!match) throw new Error('Expected a decimal amount')
  const [ , sign, digits, fraction = ''] = match
  let result = BigInt(digits) * 100n + BigInt(fraction.padEnd(2, '0').slice(0, 2))
  if (fraction.length > 2 && fraction[2] >= '5') result += 1n
  return sign === '-' ? -result : result
}

export function formatCents(value: bigint): string {
  const whole = value / 100n
  const fraction = (value < 0 ? -value : value) % 100n
  return usd.formatToParts(value < 0 && whole === 0n ? -0 : whole)
    .map((part) => part.type === 'fraction' ? String(fraction).padStart(2, '0') : part.value).join('')
}

export function currency(value: DecimalValue): string {
  return value === null ? '—' : formatCents(cents(value))
}

export function metricValue(metric: Metric, value: DecimalValue): string {
  if (value === null) return '—'
  if (ratioMetrics.has(metric)) return `${number.format(Number(value) * 100)}%`
  if (countMetrics.has(metric)) return typeof value === 'string' && /^-?\d+$/.test(value) ? count.format(BigInt(value)) : count.format(Number(value))
  return currency(value)
}

export function signedMetric(metric: Metric, value: DecimalValue): string {
  if (value === null) return '—'
  if (ratioMetrics.has(metric)) return `${Number(value) > 0 ? '+' : ''}${number.format(Number(value) * 100)} pp`
  return `${Number(value) > 0 ? '+' : ''}${metricValue(metric, value)}`
}

export function signedPercent(value: DecimalValue): string {
  return value === null ? '—' : `${Number(value) > 0 ? '+' : ''}${number.format(Number(value))}%`
}

export function axisValue(metric: Metric, value: number): string {
  return ratioMetrics.has(metric) ? `${number.format(value * 100)}%` : countMetrics.has(metric) ? count.format(value) : shortUsd.format(value)
}

export function dateLabel(value: string, format: 'day' | 'month' | 'short' = 'day'): string {
  const options: Intl.DateTimeFormatOptions = format === 'month' ? { month: 'short', year: 'numeric' }
    : format === 'short' ? { month: 'short', day: 'numeric' } : { month: 'short', day: 'numeric', year: 'numeric' }
  return new Intl.DateTimeFormat('en-US', { ...options, timeZone: 'UTC' }).format(new Date(`${value}T00:00:00Z`))
}

export function periodLabel(period: Period): string { return `${dateLabel(period.start_date)} – ${dateLabel(period.end_date)}` }
export function labelize(key: string): string {
  const name = key.replaceAll('_', ' ')
  return name.charAt(0).toUpperCase() + name.slice(1)
}

function priorYear(date: string): string {
  const [year, month, day] = date.split('-').map(Number)
  const last = new Date(Date.UTC(year - 1, month, 0)).getUTCDate()
  return `${String(year - 1).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(Math.min(day, last)).padStart(2, '0')}`
}

export function defaults(options: Options): Selection | null {
  if (!options.first_order_date || !options.last_order_date) return null
  const end = options.last_order_date
  const start = `${end.slice(0, 4)}-01-01`
  const current = { start_date: start < options.first_order_date ? options.first_order_date : start, end_date: end }
  return { current, previous: { start_date: priorYear(current.start_date), end_date: priorYear(end) }, filters: {} }
}
