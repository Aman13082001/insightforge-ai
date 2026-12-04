const baseUrl = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')
const listeners = new Set<() => void>()
let pending: Promise<void> | undefined
let readyUntil = 0
let warming = false

export function subscribeToBackend(listener: () => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

export function backendWarming() { return warming }

function setWarming(value: boolean) {
  warming = value
  listeners.forEach((listener) => listener())
}

async function wake() {
  const messageTimer = setTimeout(() => setWarming(true), 2000)
  try {
    for (const delay of [0, 2500, 5000, 9000, 14000, 18000]) {
      if (delay) await new Promise((resolve) => setTimeout(resolve, delay))
      try {
        const response = await fetch(`${baseUrl}/api/v1/live`, {
          signal: AbortSignal.timeout(5000), cache: 'no-store', headers: { Accept: 'application/json' },
        })
        if (response.ok && response.headers.get('content-type')?.includes('application/json')) {
          if ((await response.json()).status === 'alive') {
            readyUntil = Date.now() + 120_000
            return
          }
        } else {
          await response.body?.cancel()
        }
      } catch {
        // A free instance may reset the request before its process starts.
      }
    }
    throw new Error('The analytics service took too long to start. Try again shortly.')
  } finally {
    clearTimeout(messageTimer)
    setWarming(false)
  }
}

function ready(signal: AbortSignal) {
  signal.throwIfAborted()
  const shared = pending ??= wake().finally(() => { pending = undefined })
  return new Promise<void>((resolve, reject) => {
    const abort = () => reject(signal.reason)
    signal.addEventListener('abort', abort, { once: true })
    shared.then(resolve, reject).finally(() => signal.removeEventListener('abort', abort))
  })
}

export async function backendFetch(path: string, options: RequestInit, signal: AbortSignal, timeout: number) {
  if (baseUrl && Date.now() >= readyUntil) await ready(signal)
  const response = await fetch(`${baseUrl}${path}`, {
    ...options, signal: AbortSignal.any([signal, AbortSignal.timeout(timeout)]),
  })
  if (baseUrl && (!response.headers.get('content-type')?.includes('application/') || response.status === 502)) {
    readyUntil = 0
    throw new Error('The analytics service may be restarting. Try again shortly.')
  }
  return response
}
