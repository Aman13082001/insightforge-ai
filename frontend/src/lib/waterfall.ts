import type { Components, DecimalValue } from '../api/types'
import { cents } from './format'

const labels: Record<string, string> = {
  volume_effect: 'Volume', price_effect: 'Effective price', selling_price_effect: 'Effective price', unit_cost_effect: 'Unit cost',
  new_product_effect: 'Launches', discontinued_product_effect: 'Discontinuations', current_only_effect: 'Current-only sales',
  previous_only_effect: 'Previous-only sales', rounding_residual: 'Rounding residual',
}

type Step = { key: string; label: string; start: bigint; end: bigint; amount: bigint; total: boolean }

export function waterfall(previous: DecimalValue, current: DecimalValue, change: DecimalValue, components: Components) {
  if (previous === null || current === null || change === null) return null
  const prior = cents(previous), latest = cents(current), reported = cents(change)
  const rows: Step[] = [{ key: 'previous', label: 'Previous', amount: prior, start: 0n, end: prior, total: true }]
  let running = prior
  for (const [key, label] of Object.entries(labels)) {
    if (!(key in components)) continue
    const amount = cents(components[key])
    rows.push({ key, label, start: running, end: running + amount, amount, total: false })
    running += amount
  }
  rows.push({ key: 'current', label: 'Current', amount: latest, start: 0n, end: latest, total: true })
  return { rows, reported, residual: cents(components.rounding_residual), reconciled: running === latest && running - prior === reported }
}

export function barParts(step: Step) {
  const low = Number(step.start < step.end ? step.start : step.end) / 100
  const high = Number(step.start < step.end ? step.end : step.start) / 100
  const positiveBase = Math.max(0, low)
  const negativeBase = Math.min(0, high)
  return { ...step, positiveBase, negativeBase, positive: Math.max(0, high) - positiveBase, negative: Math.min(0, low) - negativeBase }
}
