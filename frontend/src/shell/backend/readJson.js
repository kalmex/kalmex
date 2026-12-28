// Opt in only for JSON reads. The backend owns each attempt's timeout and credentials.
export function transientRead(error) {
  const status = error?.status
  if ([401, 403, 404, 410].includes(status)) return false
  if (['history_access_refused', 'history_gone', 'not_a_member', 'not_found', 'trashed'].includes(error?.code)) return false
  return error?.code === 'try_again' || status === 408 || (status >= 500 && status < 600) ||
    (!status && (!error?.code || error.code === 'timeout' || error.name === 'TimeoutError' || error.name === 'AbortError'))
}

export const canRetryRead = transientRead

function wait(ms, signal) {
  return new Promise(resolve => {
    const done = () => {
      clearTimeout(timer)
      signal?.removeEventListener('abort', done)
      resolve()
    }
    const timer = setTimeout(done, ms)
    signal?.addEventListener('abort', done, { once: true })
  })
}

// The second call starts only after the first settled. Both belong to the
// same user and business, even if the tab changes during the wait.
export async function retryRead(load, signal, scope, retryResponse) {
  const initial = scope?.()
  function check() {
    signal?.throwIfAborted()
    if (scope?.() !== initial) throw new DOMException('Read cancelled', 'AbortError')
  }
  for (let attempt = 0; ; attempt++) {
    check()
    try {
      const timeout = AbortSignal.timeout(22000) // backend request budget plus response delivery
      const value = await load(signal ? AbortSignal.any([signal, timeout]) : timeout)
      check()
      if (value == null) throw new Error('Empty read')
      const retry = !attempt && retryResponse && await retryResponse(value)
      check()
      if (!retry) return value
    } catch (error) {
      check()
      if (attempt || !transientRead(error)) throw error
    }
    await wait(1000, signal)
  }
}

export function readJson(backend, path, signal) {
  return retryRead(attempt => backend.json(path, { signal: attempt }), signal, backend.readScope)
}
