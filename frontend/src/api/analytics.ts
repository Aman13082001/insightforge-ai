import { queryOptions, useQuery } from '@tanstack/react-query'
import { backendFetch } from './backend'
import type { Breakdown, Comparison, Dimension, Filters, Grain, Investigation, Metric, Options, Period, Selection, Trends } from './types'

async function request<T>(path: string, signal: AbortSignal, params?: Record<string, string | number>, body?: Selection): Promise<T> {
  const query = new URLSearchParams(Object.entries(params ?? {}).map(([key, value]) => [key, String(value)]))
  let response: Response
  try {
    response = await backendFetch(`/api/v1/analytics/${path}${query.size ? `?${query}` : ''}`, {
      method: body ? 'POST' : 'GET',
      headers: body ? { Accept: 'application/json', 'Content-Type': 'application/json' } : { Accept: 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    }, signal, path === 'investigate' ? 35_000 : 15_000)
  } catch (error) {
    if (signal.aborted) throw error
    if (error instanceof DOMException && error.name === 'TimeoutError') throw new Error('The request timed out. Try again or select a shorter period.')
    if (error instanceof Error && error.name !== 'TypeError') throw error
    throw new Error('Could not reach the analytics service. Check the connection and try again.')
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null)
    const detail = payload?.detail
    throw new Error(typeof detail === 'string' ? detail : detail?.[0]?.msg || `Analytics request failed (${response.status}).`)
  }
  return response.json() as Promise<T>
}

export function useOptions() {
  return useQuery({ queryKey: ['analytics', 'options'], queryFn: ({ signal }) => request<Options>('options', signal), staleTime: 15 * 60_000 })
}

export function useComparison(selection: Selection) {
  return useQuery({ queryKey: ['analytics', 'compare', selection], queryFn: ({ signal }) => request<Comparison>('compare', signal, undefined, selection) })
}

export function trendOptions(period: Period, filters: Filters, metric: Metric, grain: Grain = 'month', threshold = '3.5') {
  const params = { ...period, ...filters, metric, grain, threshold }
  return queryOptions({ queryKey: ['analytics', 'trends', params], queryFn: ({ signal }) => request<Trends>('trends', signal, params) })
}

export function useBreakdown(selection: Selection, dimension: Dimension, metric: Metric, limit = 12, compare = true) {
  const params = {
    ...selection.current, ...selection.filters, dimension, metric, limit,
    ...(compare ? { previous_start_date: selection.previous.start_date, previous_end_date: selection.previous.end_date } : {}),
  }
  return useQuery({ queryKey: ['analytics', 'breakdown', params], queryFn: ({ signal }) => request<Breakdown>('breakdown', signal, params) })
}

export function investigationKey(selection: Selection | null) { return ['analytics', 'investigate', selection] as const }

export function useInvestigation(selection: Selection | null) {
  return useQuery({
    queryKey: investigationKey(selection),
    queryFn: ({ signal }) => request<Investigation>('investigate', signal, undefined, selection ?? undefined),
    enabled: selection !== null,
  })
}
