import { afterEach, describe, expect, it, vi } from 'vitest'

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  vi.resetModules()
})

describe('cloud API startup', () => {
  it('shares a liveness check during spin-up and respects cancellation', async () => {
    vi.useFakeTimers()
    vi.stubEnv('VITE_API_BASE_URL', 'https://insightforge-api.onrender.com')
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response('<html>Starting</html>', { headers: { 'Content-Type': 'text/html' } }))
      .mockResolvedValueOnce(Response.json({ status: 'alive' }))
      .mockResolvedValueOnce(Response.json({ status: 'healthy' }))
    vi.stubGlobal('fetch', fetchMock)
    const { backendFetch, backendWarming } = await import('../src/api/backend')
    const cancel = new AbortController()
    const cancelled = backendFetch('/will-cancel', {}, cancel.signal, 1000).catch((reason: Error) => reason.name)
    const remaining = backendFetch('/api/v1/health', {}, new AbortController().signal, 1000)
    cancel.abort()
    expect(await cancelled).toBe('AbortError')
    await vi.advanceTimersByTimeAsync(2200)
    expect(backendWarming()).toBe(true)
    await vi.advanceTimersByTimeAsync(350)
    expect(await (await remaining).json()).toEqual({ status: 'healthy' })
    expect(backendWarming()).toBe(false)
    expect(fetchMock.mock.calls.map(([url]) => String(url).split('.com')[1]))
      .toEqual(['/api/v1/live', '/api/v1/live', '/api/v1/health'])
  })
})
