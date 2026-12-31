// Fakes for the live reader's tests: a clock whose timers run only when the test moves it, a backend
// whose live lines the test writes frames into, a page (visibility and the network), and the Web Locks and
// BroadcastChannel of one browser shared by several tabs.

export const flush = async (rounds = 6) => { for (let i = 0; i < rounds; i += 1) await new Promise((r) => setImmediate(r)) }

export function fakeClock() {
  let t = 0
  let id = 0
  const timers = new Map()
  return {
    now: () => t,
    setTimeout: (fn, ms) => { id += 1; timers.set(id, { at: t + Math.max(0, Number(ms) || 0), fn }); return id },
    clearTimeout: (k) => { timers.delete(k) },
    pending: () => timers.size,
    /** Move the clock by ms, running every timer due on the way, in order. */
    async advance(ms) {
      const end = t + ms
      await flush()
      for (;;) {
        let next = null
        for (const [k, v] of timers) if (v.at <= end && (!next || v.at < next[1].at || (v.at === next[1].at && k < next[0]))) next = [k, v]
        if (!next) break
        t = next[1].at
        timers.delete(next[0])
        next[1].fn()
        await flush()
      }
      t = end
      await flush()
    },
  }
}

export function fakeBackend() {
  const lines = []
  const refusals = []            // statuses the next requests answer with, in order
  const encoder = new TextEncoder()
  return {
    lines,
    gone: false,                 // no server at the other end: every request fails before it arrives
    tries: 0,
    refuse(status) { refusals.push(status) },
    open: () => lines.filter((l) => !l.aborted && !l.ended),
    async request(path, init = {}) {
      this.tries += 1
      if (this.gone) throw new TypeError('Failed to fetch')
      const line = { path, init, aborted: false, ended: false }
      lines.push(line)
      if (refusals.length) {
        line.ended = true
        return { ok: false, status: refusals.shift(), body: null }
      }
      const queue = []
      let waiting = null
      const deliver = (item) => { if (waiting) { const w = waiting; waiting = null; w.resolve(item) } else queue.push(item) }
      line.send = (frame) => deliver({ value: encoder.encode(typeof frame === 'string' ? frame : `data: ${JSON.stringify(frame)}\n\n`), done: false })
      line.end = () => { line.ended = true; deliver({ value: undefined, done: true }) }
      line.drop = () => {
        line.ended = true
        const error = new TypeError('network error')
        if (waiting) { const w = waiting; waiting = null; w.reject(error) } else queue.push({ error })
      }
      const signal = init.signal
      if (signal) {
        signal.addEventListener('abort', () => {
          line.aborted = true
          const error = Object.assign(new Error('aborted'), { name: 'AbortError' })
          if (waiting) { const w = waiting; waiting = null; w.reject(error) } else queue.push({ error })
        })
      }
      const body = { getReader: () => ({ read: () => new Promise((resolve, reject) => {
        if (queue.length) { const item = queue.shift(); return item.error ? reject(item.error) : resolve(item) }
        waiting = { resolve, reject }
      }) }) }
      return { ok: true, status: 200, body }
    },
  }
}

/** A page: its visibility and the network, with the events the reader listens to. */
export function fakePage() {
  const listeners = { document: new Map(), window: new Map() }
  const add = (where) => (event, fn) => { if (!listeners[where].has(event)) listeners[where].set(event, new Set()); listeners[where].get(event).add(fn) }
  const remove = (where) => (event, fn) => { listeners[where].get(event)?.delete(fn) }
  const fire = (where, event) => { for (const fn of [...(listeners[where].get(event) || [])]) fn({ type: event }) }
  const document = { visibilityState: 'visible', addEventListener: add('document'), removeEventListener: remove('document') }
  const target = { addEventListener: add('window'), removeEventListener: remove('window') }
  const navigator = { onLine: true }
  return {
    document, target, navigator, listeners,
    hide() { document.visibilityState = 'hidden'; fire('document', 'visibilitychange') },
    show() { document.visibilityState = 'visible'; fire('document', 'visibilitychange') },
    offline() { navigator.onLine = false; fire('window', 'offline') },
    online() { navigator.onLine = true; fire('window', 'online') },
  }
}

/** Web Locks and BroadcastChannel of one browser (the tabs share them). `steal: true` takes a held lock at once, as
 *  the Web Locks API does: the holder's request rejects with AbortError while its callback keeps running.
 *  `mute(channel)` stops one tab's channel from sending (a frozen leader relays nothing; headless freezing does not). */
export function fakeBrowser() {
  const held = new Map()          // name -> the holder { release, steal }
  const queues = new Map()        // name -> [{ grant, signal }]
  const channels = new Map()      // name -> Set of channel objects
  const made = []                 // every channel, in the order the tabs made them
  function grantNext(name) {
    const queue = queues.get(name) || []
    while (queue.length && !held.has(name)) {
      const next = queue.shift()
      if (next.signal && next.signal.aborted) continue
      next.grant()
    }
  }
  const locks = {
    request(name, options, callback) {
      return new Promise((resolve, reject) => {
        const grant = () => {
          const holder = {}
          holder.release = () => { if (held.get(name) === holder) { held.delete(name); grantNext(name) } }
          holder.steal = () => { held.delete(name); reject(Object.assign(new Error('stolen'), { name: 'AbortError' })) }
          held.set(name, holder)
          Promise.resolve().then(() => callback({ name })).then((v) => { holder.release(); resolve(v) }, (e) => { holder.release(); reject(e) })
        }
        if (options && options.steal) {
          if (options.signal) { reject(Object.assign(new Error('steal with a signal'), { name: 'NotSupportedError' })); return }
          const holder = held.get(name)
          if (holder) holder.steal()
          grant()
          return
        }
        const signal = options && options.signal
        if (signal) signal.addEventListener('abort', () => {
          const queue = queues.get(name) || []
          const at = queue.findIndex((q) => q.grant === grant)
          if (at >= 0) { queue.splice(at, 1); reject(Object.assign(new Error('aborted'), { name: 'AbortError' })) }
        })
        if (!queues.has(name)) queues.set(name, [])
        queues.get(name).push({ grant, signal })
        grantNext(name)
      })
    },
    async query() { return { held: [...held.keys()].map((name) => ({ name })), pending: [] } },
  }
  class Channel {
    constructor(name) {
      this.name = name
      this.onmessage = null
      this.muted = false
      if (!channels.has(name)) channels.set(name, new Set())
      channels.get(name).add(this)
      made.push(this)
    }
    postMessage(data) {
      if (this.muted) return
      for (const other of channels.get(this.name) || []) {
        if (other !== this) setImmediate(() => { if (other.onmessage) other.onmessage({ data: structuredClone(data) }) })
      }
    }
    close() { channels.get(this.name)?.delete(this) }
  }
  return { locks, Channel, held, channels: made, mute: (channel) => { channel.muted = true } }
}
