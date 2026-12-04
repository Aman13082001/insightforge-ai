import { backendFetch } from './backend'

export type Health = 'healthy' | 'unavailable'

export async function fetchHealth(signal: AbortSignal): Promise<Health> {
  const response = await backendFetch('/api/v1/health', {
    cache: 'no-store',
    headers: { Accept: 'application/json' },
  }, signal, 9000)

  if (!response.ok) return 'unavailable'

  const body = await response.json()
  return body?.status === 'healthy' ? 'healthy' : 'unavailable'
}
