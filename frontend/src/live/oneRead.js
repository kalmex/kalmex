// One list, one read at a time. Every list this window shows is asked for through one of these, so the same address is
// never on its way twice: whoever asks while a read is out waits for the one read that follows it, however many ask.
// The answer that was on its way may be older than the change; the one after it is not, so no change is missed.
//
//   const ask = oneRead(async () => { show(await backend.json('/background/open-items')) })
//   ask()      -> a promise that ends when the newest asked read is over (`read` tells its own failures)
//
// A change is told once. So a read that failed (it threw, or answered false) is asked for again after a while, as long as
// `wanted()` says that somebody still shows the list: without that, one bad moment of the server hides a waiting card.

export const AGAIN_MS = 20000

export function oneRead(read, { wanted = () => true } = {}) {
  let under = null           // the run that is out
  let sent = false           // its read has gone out: what changes from here on needs one more
  let again = false
  let later
  async function run() {
    let failed
    do {
      again = false
      sent = true
      try { failed = (await read()) === false } catch { failed = true }          // the reader shows its own failure
    } while (again)
    under = null
    if (failed && wanted()) {
      later = setTimeout(() => { if (wanted()) ask() }, AGAIN_MS)
      later.unref?.()
    }
  }
  function ask() {
    clearTimeout(later)
    if (under) {
      if (sent) again = true
      return under
    }
    sent = false             // the asks of one moment are one read
    under = Promise.resolve().then(run)
    return under
  }
  return ask
}

const LATER = 30000

/** `fn` once, when the next of these times has passed: a card or a line that runs out changes by itself, no note says so.
 *  One that should be over and is still listed (this computer's clock runs ahead) is asked for again a little later.
 *  -> stop it */
export function whenNextRunsOut(times, fn) {
  const left = times.map(time => Date.parse(time) - Date.now()).filter(Number.isFinite).map(ms => (ms > 0 ? ms + 500 : LATER))
  if (!left.length) return () => {}
  const timer = setTimeout(fn, Math.min(...left, 2 ** 31 - 1))
  return () => clearTimeout(timer)
}
