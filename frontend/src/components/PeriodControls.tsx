import { CalendarDays, ChevronDown, Search } from 'lucide-react'
import { useId, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import type { Filters, Options, Period, Selection } from '../api/types'
import { dateLabel } from '../lib/format'

function RangeInputs({ value, name, setValue }: { value: Period; name: string; setValue: (value: Period) => void }) {
  return <fieldset className="date-range"><legend>{name} period</legend><div className="date-fields">
    <label><span>Start</span><input type="date" required aria-label={`${name} start date`} value={value.start_date}
      onChange={(event) => setValue({ ...value, start_date: event.target.value })} /></label>
    <label><span>End</span><input type="date" required aria-label={`${name} end date`} value={value.end_date}
      onChange={(event) => setValue({ ...value, end_date: event.target.value })} /></label>
  </div></fieldset>
}

export function SelectControl({ label, value, choices, onChange, all }: {
  label: string; value: string; choices: { value: string; label: string }[]; onChange: (value: string) => void; all?: string
}) {
  const id = useId()
  return <div className="field"><label htmlFor={id}>{label}</label><span className="select-wrap">
    <select id={id} value={value} onChange={(event) => onChange(event.target.value)}>
      {all && <option value="">{all}</option>}
      {choices.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
    </select><ChevronDown size={15} aria-hidden="true" /></span></div>
}

const selectorKeys = [{ key: 'region', title: 'Region', source: 'regions', all: 'All regions' },
  { key: 'category', title: 'Category', source: 'categories', all: 'All categories' },
  { key: 'segment', title: 'Customer segment', source: 'segments', all: 'All segments' }] as const

function validRange(period: Period) {
  const duration = (Date.parse(period.end_date) - Date.parse(period.start_date)) / 86_400_000
  return Number.isFinite(duration) && duration >= 0 && duration < 3660
}

export function PeriodForm({ initial, options, onApply, onEdit, single = false, submitLabel = 'Apply filters', busy = false, extra }: {
  initial: Selection; options: Options; onApply: (selection: Selection) => void; onEdit?: () => void
  single?: boolean; submitLabel?: string; busy?: boolean; extra?: ReactNode
}) {
  const [draft, setDraft] = useState(initial)
  const [error, setError] = useState('')

  function edit(next: Selection) {
    setError('')
    setDraft(next)
    onEdit?.()
  }

  function updateFilter(key: keyof Filters, value: string) {
    const filters = { ...draft.filters }
    if (!value) delete filters[key]
    else if (key === 'product_id') filters.product_id = Number(value)
    else filters[key] = value
    edit({ ...draft, filters })
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!validRange(draft.current) || (!single && !validRange(draft.previous))) {
      setError('Choose ordered dates with at most 3,660 days in each period.')
      return
    }
    onApply(draft)
  }

  return <form className="period-form" onSubmit={submit}>
    <div className="range-grid">
      <RangeInputs value={draft.current} name="Current" setValue={(current) => edit({ ...draft, current })} />
      {!single && <RangeInputs value={draft.previous} name="Previous" setValue={(previous) => edit({ ...draft, previous })} />}
    </div>
    <div className="filter-grid">
      {selectorKeys.map(({ key, title, source, all }) => <SelectControl key={key} label={title} all={all}
        value={draft.filters[key] ?? ''} choices={options[source].map((label) => ({ label, value: label }))}
        onChange={(value) => updateFilter(key, value)} />)}
      <label className="field"><span>Product ID</span><input type="number" min={1} max={2147483647} step={1} placeholder="All products"
        value={draft.filters.product_id ?? ''} onChange={(event) => updateFilter('product_id', event.target.value)} /></label>
    </div>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <div className="form-actions"><button className="button button-primary" type="submit" disabled={busy}><Search size={16} aria-hidden="true" />{submitLabel}</button>{extra}</div>
  </form>
}

export function PeriodPopover({ selection, options, apply, single }: {
  selection: Selection; options: Options; apply: (selection: Selection) => void; single?: boolean
}) {
  const disclosure = useRef<HTMLDetailsElement>(null)
  const { start_date: start, end_date: end } = selection.current
  const label = `${dateLabel(start, start.slice(0, 4) === end.slice(0, 4) ? 'short' : 'day')} – ${dateLabel(end)}`
  return <details ref={disclosure} className="period-disclosure">
    <summary className="button period-trigger" aria-label={`Edit dates and filters for ${label}`}><CalendarDays size={16} aria-hidden="true" />{label}<ChevronDown size={14} aria-hidden="true" /></summary>
    <div className="period-overlay"><PeriodForm initial={selection} options={options} single={single} onApply={(next) => {
      apply(next)
      if (disclosure.current) disclosure.current.open = false
    }} /></div>
  </details>
}
