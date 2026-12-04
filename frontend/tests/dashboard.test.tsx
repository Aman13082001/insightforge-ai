import { act, cleanup, configure, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import { Waterfall } from '../src/components/Waterfall'
import { cents, currency } from '../src/lib/format'
import { barParts, waterfall } from '../src/lib/waterfall'

const options = { first_order_date: '2024-01-01', last_order_date: '2025-12-31', regions: ['East', 'West'], categories: ['Tools'], segments: ['Consumer'] }
const current = { start_date: '2025-01-01', end_date: '2025-12-31' }
const previous = { start_date: '2024-01-01', end_date: '2024-12-31' }
const metrics = { revenue: '100.01', total_cost: '70.00', gross_profit: '30.01', gross_profit_margin: '0.300070',
  completed_order_count: 5, average_order_value: '20.00', weighted_average_selling_price: '10.00',
  weighted_average_discount: '0.0000', units_sold: 10, unique_purchasing_customers: 4 }
const evidence = { metric_name: 'revenue', numerical_evidence: { revenue: '100.01' }, periods: { current, previous },
  applied_filters: {}, calculation_method: 'Sum completed line revenue.', query_provenance: [], limitations: [] }
const comparison = { current: { period: current, days: 365, coverage: 'covered', matching_sales: true, metrics },
  previous: { period: previous, days: 366, coverage: 'covered', matching_sales: true, metrics },
  changes: Object.fromEntries(Object.keys(metrics).map((key) => [key, { absolute_change: '0.00', percentage_change: '0.0000', percentage_status: 'calculated' }])),
  equal_period_lengths: false, overlap_days: 0, evidence }

const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
const fetchMock = vi.fn<typeof fetch>()
configure({ asyncUtilTimeout: 5000 })

function renderAt(route: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[route]}><App /></MemoryRouter></QueryClientProvider>)
}

function standardApi(url: string) {
  if (url.includes('/options')) return json(options)
  if (url.includes('/compare')) return json(comparison)
  if (url.includes('/trends')) return json({ grain: 'month', metric: 'revenue', threshold: '3.5', points: [], anomalies: [], evidence })
  if (url.includes('/breakdown')) return json({ dimension: 'region', metric: 'revenue', rank_by: 'absolute_change',
    positive_contributors: [], negative_contributors: [], group_count: 0, unchanged_count: 0, undefined_count: 0, evidence })
  throw new Error(`Unexpected URL ${url}`)
}

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    width: 600, height: 260, top: 0, bottom: 260, left: 0, right: 600, x: 0, y: 0, toJSON: () => ({}),
  })
  window.localStorage.clear()
  fetchMock.mockReset()
})
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

describe('dashboard integration', () => {
  it('loads data coverage and renders an empty database state', async () => {
    let respond!: (data: Response) => void
    fetchMock.mockImplementation(() => new Promise((resolve) => { respond = resolve }))
    renderAt('/')
    expect(await screen.findByRole('status', { name: 'Loading data coverage' })).toBeTruthy()
    await act(() => { respond(json({ ...options, first_order_date: null, last_order_date: null })) })
    expect(await screen.findByText('No order history')).toBeTruthy()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('renders a backend failure and retries the data coverage query', async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: 'Database temporarily unavailable' }, 503))
      .mockResolvedValueOnce(json({ ...options, last_order_date: null, first_order_date: null }))
    renderAt('/')
    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(screen.getByText('Database temporarily unavailable')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('No order history')).toBeTruthy()
  })

  it('applies region filters on submission and sends both comparison dates', async () => {
    const payloads: unknown[] = []
    fetchMock.mockImplementation(async (url, init) => {
      if (String(url).includes('/compare')) payloads.push(JSON.parse(String(init?.body)))
      return standardApi(String(url))
    })
    renderAt('/revenue')
    await screen.findByRole('heading', { name: 'Revenue analytics' })
    await waitFor(() => expect(payloads).toHaveLength(1))
    expect(await screen.findByText('$100.01')).toBeTruthy()
    await userEvent.click(screen.getByLabelText(/edit dates and filters/i))
    await userEvent.selectOptions(screen.getByLabelText('Region'), 'West')
    expect(payloads).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
    await waitFor(() => expect(payloads).toHaveLength(2))
    expect(payloads[1]).toEqual({ current, previous, filters: { region: 'West' } })
    expect(await screen.findByText('No groups matched these dates and filters.')).toBeTruthy()
  })

  it('starts investigation on demand and aborts it when filters change', async () => {
    let pendingSignal: AbortSignal | null | undefined
    fetchMock.mockImplementation(async (url, init) => {
      if (String(url).includes('/options')) return json(options)
      pendingSignal = init?.signal
      return new Promise((_, reject) => pendingSignal?.addEventListener('abort', () => reject(pendingSignal?.reason), { once: true }))
    })
    renderAt('/investigation')
    const run = await screen.findByRole('button', { name: 'Run investigation' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await userEvent.click(run)
    expect(await screen.findByRole('status', { name: 'Investigation in progress' })).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Region'), 'East')
    await waitFor(() => expect(pendingSignal?.aborted).toBe(true))
    expect(screen.getByText('Ready to investigate')).toBeTruthy()
  })

  it('preserves the health check and manual retry', async () => {
    fetchMock.mockResolvedValueOnce(json({ status: 'unavailable' }, 503)).mockResolvedValueOnce(json({ status: 'healthy' }))
    renderAt('/health')
    expect(await screen.findByText('Service unavailable')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Check again' }))
    expect(await screen.findByText('Connected')).toBeTruthy()
    expect(fetchMock.mock.calls.every(([url]) => String(url).endsWith('/api/v1/health'))).toBe(true)
  })
})

describe('waterfall reconciliation', () => {
  const parts = { volume_effect: '-5.10', price_effect: '1.20', rounding_residual: '-0.01' }
  it('uses exact cents, supports zero crossings and refuses a mismatched total', () => {
    const bridge = waterfall('2.00', '-1.91', '-3.91', parts)
    expect(bridge?.reconciled).toBe(true)
    expect(bridge?.residual).toBe(-1n)
    expect(barParts(bridge!.rows[1])).toMatchObject({ positive: 2, negative: -3.1 })
    expect(waterfall('2.00', '-1.92', '-3.91', parts)?.reconciled).toBe(false)
    expect(waterfall(null, '-1.91', '-3.91', parts)).toBeNull()
    expect(cents('9007199254740993.07')).toBe(900719925474099307n)
    expect(currency('9007199254740993.07')).toBe('$9,007,199,254,740,993.07')
  })

  it('renders reconciliation status and accessible contribution values', () => {
    render(<Waterfall title="Revenue waterfall" previous="2.00" current="-1.91" change="-3.91" components={parts} />)
    expect(screen.getByText('Reconciled')).toBeTruthy()
    expect(screen.getByRole('table', { name: 'Revenue waterfall contributions', hidden: true })).toBeTruthy()
    expect(screen.getAllByText('-$0.01').length).toBeGreaterThan(0)
  })
})
