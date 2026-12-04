import { BadgeCheck, CircleAlert } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Components, DecimalValue } from '../api/types'
import { axisValue, formatCents } from '../lib/format'
import { barParts, waterfall } from '../lib/waterfall'
import { Empty, Panel } from './State'

export function Waterfall({ title, previous, current, change, components }: {
  title: string; previous: DecimalValue; current: DecimalValue; change: DecimalValue; components: Components
}) {
  const model = waterfall(previous, current, change, components)
  if (!model) return <Panel title={title}><Empty description="Both periods need recorded data to reconcile this waterfall." /></Panel>
  const chartRows = model.rows.filter((row) => row.total || row.amount !== 0n).map(barParts)
  const color = (row: typeof chartRows[number]) => row.total ? 'var(--blue)' : row.amount >= 0 ? 'var(--mint)' : 'var(--red)'
  const StatusIcon = model.reconciled ? BadgeCheck : CircleAlert
  return <Panel title={title} subtitle="Previous total, signed contributions, and current total" action={
    <span className={`change ${model.reconciled ? 'positive' : 'negative'}`}><StatusIcon size={15} aria-hidden="true" />
      {model.reconciled ? 'Reconciled' : 'Does not reconcile'}</span>
  }>
    <div className="waterfall-summary"><div><span>Net change</span><strong>{formatCents(model.reported)}</strong></div>
      <div><span>Rounding residual</span><strong>{formatCents(model.residual)}</strong></div></div>
    <div className="waterfall-scroll"><div className="chart-frame waterfall-chart" role="group" aria-label={title}>
      <ResponsiveContainer width="100%" height="100%" minWidth={0}>
        <BarChart data={chartRows} stackOffset="sign" accessibilityLayer margin={{ top: 12, right: 12, left: 0, bottom: 22 }}>
          <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 5" />
          <XAxis dataKey="label" interval={0} fontSize={11} height={50} angle={-20} textAnchor="end" tickMargin={10} stroke="var(--muted)" axisLine={false} tickLine={false} />
          <YAxis width={62} tickFormatter={(value: number) => axisValue('revenue', value)} stroke="var(--muted)" fontSize={12} axisLine={false} tickLine={false} />
          <ReferenceLine y={0} stroke="var(--line-strong)" />
          <Tooltip cursor={{ fill: 'var(--soft)' }} content={({ active, payload }) => {
            const row = payload?.[0]?.payload as typeof chartRows[number] | undefined
            return active && row ? <div className="chart-tooltip"><strong>{row.label}</strong><div><span>{row.total ? 'Total' : 'Contribution'}</span>
              <b>{formatCents(row.amount)}</b></div></div> : null
          }} />
          <Bar dataKey="positiveBase" stackId="bridge" fill="transparent" isAnimationActive={false} />
          <Bar dataKey="negativeBase" stackId="bridge" fill="transparent" isAnimationActive={false} />
          <Bar dataKey="positive" stackId="bridge" maxBarSize={46} isAnimationActive={false}>{chartRows.map((row) => <Cell key={row.key} fill={color(row)} />)}</Bar>
          <Bar dataKey="negative" stackId="bridge" maxBarSize={46} isAnimationActive={false}>{chartRows.map((row) => <Cell key={row.key} fill={color(row)} />)}</Bar>
        </BarChart>
      </ResponsiveContainer>
    </div></div>
    <details className="chart-data waterfall-data"><summary>View all contributions</summary>
      <div className="table-scroll"><table><caption className="sr-only">{title} contributions</caption>
        <thead><tr><th>Component</th><th>Amount</th><th>Running total</th></tr></thead>
        <tbody>{model.rows.map((row) => <tr key={row.key}><th scope="row">{row.label}</th><td>{formatCents(row.amount)}</td><td>{formatCents(row.end)}</td></tr>)}</tbody>
      </table></div>
    </details>
  </Panel>
}
