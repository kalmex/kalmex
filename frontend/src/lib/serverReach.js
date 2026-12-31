// Whether the server answers right now. The browser's "offline" speaks of the internet: a server on this computer or in
// this network answers without it, so the word is a hint to ask, never the answer.
export const REACH_PATH = '/health'            // public, no data, no cost: status and version
export const REACH_MS = 5000

const plainSleep = (ms, signal) => new Promise(resolve => {
  const timer = setTimeout(resolve, ms)
  signal.addEventListener('abort', () => clearTimeout(timer), { once: true })
})

/** true when the server answered within REACH_MS. Never throws. */
export async function serverAnswers(backend, { sleep = plainSleep } = {}) {
  const call = new AbortController(), timer = new AbortController()
  const late = sleep(REACH_MS, timer.signal).then(() => { call.abort(); return false })
  const asked = (async () => {
    try { return !!(await backend.request(REACH_PATH, { signal: call.signal, workspace: false }))?.ok } catch { return false }
  })()
  try { return await Promise.race([asked, late]) } finally { timer.abort() }
}
