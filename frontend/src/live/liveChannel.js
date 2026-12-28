// The web reader of the live channel (S123 - LIVE-L3, live channel design 2.6 to 2.8): one live line for one person in
// one business, GET /brain/v2/live?after=<cursor>, read with fetch (never EventSource: the token never rides in a URL).
//
// The line carries only "this changed": a registry item key (kind), the id of what changed and its chat, never a word,
// a title or an amount. The reader holds no data. Each screen that shows a
// registry item subscribes with its kinds and its own read (useLive.js); the reader only calls that read again, with
// nothing in its hand:
//   ready  {after}       the person's newest readable note: the cursor of a line opened from now (no `after`); a
//                        line opened with a cursor keeps it, because the replay of what it missed comes after `ready`
//   note   {seq, kind}   every subscriber of that kind reads again (one that shows a single chat: unless the note names another)
//   reset  {after}       every subscriber reads again, once (the cursor could not be continued)
//   again  {seq}         the server's window ended: connect again at once from seq
//   closed {code}        access changed: every tab says so to its backend client (refused()), which asks the server what
//                        this person may see now; the line connects again after the back-off. A refused line does too: the
//                        reader never decides that access is over, it is stopped by the screen that owns it
// Reads are folded per subscriber: the first note starts a GATHER_MS wait (the frames of one chunk, a `ready` and its
// replay, fold into one read), at most one read runs at a time and the next starts at least SPACING_MS after the last
// began; a note during a read gives exactly one more read after it. So a burst of notes costs a screen at most one read
// per SPACING_MS (the design's "at most once per 300 ms"; 50 notes in 1 s give at most 4 reads), and the last note is
// never dropped.
//
// The cursor is kept per (person, business), in memory for the tab, and carried as one value across every line the tab
// or its browser opens: it moves only when a note, a reset or an `again` has been applied, never on
// a promise of notes still to come. So a line opened with a cursor keeps the cursor it sent until the replay's notes come
// (a drop between `ready` and the replay connects again from the same cursor, never past the replay). Every new line, a
// reconnect or a new leader, starts from the last applied cursor (`after=0` is a cursor, not "from now": L2's contract).
// The first cursor of a page is the number the app's first answer names (GET /account/me `live_after`), taken before any
// list is read, so nothing that changed since is lost and nothing is read twice for it. A line opened without one (a
// server that does not say it, a new leader that never learnt one) starts "from now", and every mounted screen reads
// once at its `ready`.
//
// When the line is open (design 2.8):
//   - a tab hidden for HIDDEN_MS (5 minutes) stops wanting the line and closes it; visible again, the line opens again
//     from the cursor and what changed meanwhile is read, nothing else. Where another tab kept the line, the two cursors
//     tell: the same number, nothing was missed; else every subscriber reads once;
//   - offline, the line is closed and nothing is tried until the browser says it is online, then it connects at once;
//   - a dropped line connects again after 1 s, doubling with jitter to 40 s; 45 s without a byte (a keepalive comes every
//     15 s) counts as dropped; a tab that becomes visible on a line silent for longer than STALE_MS connects at once.
// One line per browser, not per tab (HTTP/1.1 gives a browser about 6 connections to one host, design O2 and O3, and
// every tab with an open chat holds one for its chat already): the tabs of one person and business elect one leader
// with a Web Lock; the leader holds the line and passes every frame to the other tabs on a BroadcastChannel, with its
// cursor, and each tab calls its own screens' reads. A tab that joins asks the leader for its cursor, so it holds one
// before it may have to take the line over. A tab that does not want the line (hidden 5 minutes) leaves the election,
// so the line closes only when no tab of the browser wants it. The leader says it is alive every KEEPALIVE_MS; a
// visible tab that hears nothing from it for LEADER_QUIET_MS (a frozen leader: a phone's background tab keeps its lock
// and runs nothing) takes the lock from it and the line over, and the old leader, when it runs again, follows.

import { backoff, parseEvents } from '../lib/sseFrames.js'
import { WORKSPACE_HEADER } from '../lib/backendRequest.js'

export const GATHER_MS = 100
export const SPACING_MS = 340
export const HIDDEN_MS = 5 * 60 * 1000
export const STALL_MS = 45000
export const STALE_MS = 20000
export const KEEPALIVE_MS = 15000                   // the server's keepalive; the leader tells the other tabs as often
export const LEADER_QUIET_MS = KEEPALIVE_MS + 10000 // a leader silent this long is frozen or gone: a visible tab takes over
export const LIVE_PATH = '/brain/v2/live'

const cursors = new Map()

/** The cursor's key: one cursor per person and business, never shared between businesses or people. */
export function cursorKey(person, business) {
  return `${person}:${business}`
}

/** The cursor this tab holds for a person in a business (undefined: never connected). For tests and the journey. */
export function cursorOf(person, business, store = cursors) {
  return store.get(cursorKey(person, business))
}

function browserEnv() {
  const g = globalThis
  return {
    document: g.document || null,
    target: typeof g.addEventListener === 'function' ? g : null,
    navigator: g.navigator || {},
    Channel: typeof g.BroadcastChannel === 'function' ? g.BroadcastChannel : null,
    setTimeout: (fn, ms) => g.setTimeout(fn, ms),
    clearTimeout: (id) => g.clearTimeout(id),
    now: () => Date.now(),
  }
}

/** One subscriber's reads: folded, one at a time, never a later note dropped. */
function scheduler(reread, env, gatherMs, spacingMs, invalidate) {
  let timer = null
  let running = false
  let again = false
  let started = -Infinity
  let alive = true
  async function fire() {
    timer = null
    if (!alive) return
    running = true
    started = env.now()
    try { await reread() } catch { /* the screen says its own failure; the next note reads again */ }
    running = false
    if (again && alive) { again = false; poke() }
  }
  function poke() {
    if (!alive) return
    invalidate?.()
    if (running) { again = true; return }
    if (timer !== null) return
    timer = env.setTimeout(fire, Math.max(gatherMs, started + spacingMs - env.now()))
  }
  function stop() {
    alive = false
    if (timer !== null) env.clearTimeout(timer)
    timer = null
  }
  return { poke, stop }
}

/** The reader of one person in one business. createLiveReader({ backend, person, business }) -> { subscribe, stop }.
 *  subscribe(kinds, reread, invalidate, chat) -> unsubscribe: reread() is called with no argument when a note of one of the
 *  kinds comes (folded), and once after a reset or after the tab wakes. */
export function createLiveReader({ backend, person, business, after = null, env: given = null, gatherMs = GATHER_MS, spacingMs = SPACING_MS, hiddenMs = HIDDEN_MS,
  stallMs = STALL_MS, staleMs = STALE_MS, keepaliveMs = KEEPALIVE_MS, leaderQuietMs = LEADER_QUIET_MS, cursorStore = cursors } = {}) {
  const env = { ...browserEnv(), ...(given || {}) }
  const key = cursorKey(person, business)
  if (Number.isInteger(after) && after >= 0 && !cursorStore.has(key)) cursorStore.set(key, after)
  const subscribers = new Set()
  const cleanups = []
  let stopped = false
  let asleep = false
  let leading = false
  let resign = null            // ends this tab's turn as leader (the lock is released)
  let joining = null           // aborts this tab's place in the election
  let controller = null        // the open line's request
  let lineEnd = null           // why the open line was cut by this tab: 'sleep' | 'offline' | 'stale' | 'stop'
  let lastByte = env.now()
  let woke = false             // the tab slept: whether it missed notes is known at the first word of the line
  let hiddenTimer = null
  let pause = null             // the wait between two connects, ended early by `online`, a wake or stop
  let attempt = 0              // connects since the last `ready` (the back-off)
  let generation = 0           // one leading loop at a time: leaving ends the loop of this generation
  let beat = null              // the leader's "alive" to the other tabs
  let quiet = null             // a follower's wait for the leader: it fires when the leader said nothing too long

  const channelName = `kalmex-live:${key}`
  const channel = env.Channel ? new env.Channel(channelName) : null

  // ------------------------------------------------------------------ what a frame does in this tab
  function setCursor(value) {
    if (Number.isInteger(value) && value >= 0) cursorStore.set(key, value)
  }
  function pokeAll() {
    for (const s of subscribers) s.scheduler.poke()
  }
  /** The leader's cursor after a frame of its line was applied. `blind`: the line was opened without a cursor. */
  function advance(frame, blind) {
    if (frame.type === 'ready') {
      if (blind) setCursor(frame.after)       // from now: the line starts at the newest note
      // opened with a cursor: the replay of what was missed follows `ready`; the cursor stays until its notes come
    } else if (frame.type === 'note') {
      const now = cursorStore.get(key)
      if (Number.isInteger(frame.seq) && (now === undefined || frame.seq > now)) setCursor(frame.seq)
    } else if (frame.type === 'reset') {
      setCursor(frame.after)
    } else if (frame.type === 'again') {
      setCursor(frame.seq)
    }
  }
  /** The reads a frame asks of this tab's screens (every tab, the leader and the others). */
  function react(frame) {
    if (frame.type === 'note') {
      for (const s of subscribers) if (s.kinds.has(frame.kind) && !(s.chat && frame.chat && s.chat !== frame.chat)) s.scheduler.poke()
    } else if (frame.type === 'reset') {
      pokeAll()
    }
  }
  /** The leader tells the other tabs its cursor (and that it is alive). */
  function tell(extra = {}) {
    if (channel) channel.postMessage({ ...extra, cursor: cursorStore.get(key) })
  }
  // A decision can finish before the durable note arrives. Wake both leader and followers
  // without advancing a cursor or broadcasting any record, outcome or count.
  const decision = () => react({ type: 'note', kind: 'actions.waiting' })
  if (backend.on) cleanups.push(backend.on(event => {
    if (event !== 'action-decision' || stopped) return
    decision()
    channel?.postMessage({ decision: true })
  }))
  if (channel) {
    channel.onmessage = (event) => {
      const data = event && event.data
      if (stopped || !data) return
      if (data.decision) { decision(); return }
      if (data.closed) { backend.refused?.(); return }
      if (data.ask) { if (leading) tell(); return }
      if (leading || asleep) return
      heard()
      const missed = woke && Number.isInteger(data.cursor) && !(cursorStore.get(key) >= data.cursor)
      if (Number.isInteger(data.cursor)) woke = false
      setCursor(data.cursor)                   // the leader's cursor is the browser's one cursor
      if (missed) pokeAll()                    // it slept while another tab's line went on
      const frame = data.frame
      if (!frame || typeof frame.type !== 'string') return
      react(frame)
      // a line opened without a cursor: every screen of this tab reads once at its `ready`
      if (frame.type === 'ready' && data.blind) pokeAll()
    }
  }

  // ------------------------------------------------------------------ a frozen leader: a visible tab takes over
  function heard() {
    if (quiet !== null) env.clearTimeout(quiet)
    quiet = null
    if (!channel || stopped || asleep || leading) return
    quiet = env.setTimeout(silent, leaderQuietMs)
  }
  function silent() {
    quiet = null
    if (stopped || asleep || leading) return
    const visible = !(env.document && env.document.visibilityState === 'hidden')
    if (!visible || !online()) { heard(); return }
    // the leader relayed no frame and no "alive" for a keepalive and a margin: it holds the lock and runs nothing
    if (joining) joining.abort()
    joining = null
    join(true)
  }
  function beatOn() {
    beatOff()
    if (!channel) return
    const tick = () => { tell(); beat = env.setTimeout(tick, keepaliveMs) }
    beat = env.setTimeout(tick, keepaliveMs)
  }
  function beatOff() {
    if (beat !== null) env.clearTimeout(beat)
    beat = null
  }

  // ------------------------------------------------------------------ the line (only the leader holds one)
  function cut(why) {
    lineEnd = why
    if (controller) controller.abort()
  }

  async function once() {
    controller = new AbortController()
    const connection = controller
    lineEnd = null
    lastByte = env.now()
    let stall = null
    const watch = () => {
      stall = env.setTimeout(() => {
        if (env.now() - lastByte >= stallMs) connection.abort()
        else watch()
      }, Math.max(1000, stallMs - (env.now() - lastByte)))
    }
    watch()
    try {
      const after = cursorStore.get(key)
      const blind = after === undefined
      const path = blind ? LIVE_PATH : `${LIVE_PATH}?after=${after}`
      const response = await backend.request(path, { signal: connection.signal, workspace: false,
        headers: { [WORKSPACE_HEADER]: business } })
      if (!response.ok) throw Object.assign(new Error(`live ${response.status}`), { status: response.status })
      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) return 'ended'
        lastByte = env.now()
        buffer += decoder.decode(value, { stream: true })
        const { events, rest } = parseEvents(buffer)
        buffer = rest
        for (const frame of events) {
          if (!frame || typeof frame.type !== 'string') continue
          if (frame.type === 'closed') {
            backend.refused?.()
            channel?.postMessage({ closed: true })
            return 'closed'
          }
          advance(frame, blind)
          react(frame)
          tell({ frame, blind })
          if (frame.type === 'ready') {
            attempt = 0
            woke = false                       // the line goes on from this tab's own cursor: what it missed is replayed
            // a line without a cursor: every mounted screen reads once before the line is trusted
            if (blind) pokeAll()
          }
          if (frame.type === 'again') return 'again'
        }
      }
    } catch (error) {
      if (lineEnd) return lineEnd
      throw error
    } finally {
      env.clearTimeout(stall)
      connection.abort()
      if (controller === connection) controller = null
    }
  }

  const online = () => env.navigator.onLine !== false
  function wait(ms) {
    return new Promise((resolve) => {
      const timer = ms === null ? null : env.setTimeout(done, ms)
      function done() { if (timer !== null) env.clearTimeout(timer); if (pause === done) pause = null; resolve() }
      pause = done
    })
  }
  function endPause() {
    if (pause) pause()
  }

  async function lead() {
    const mine = generation
    const over = () => stopped || asleep || mine !== generation
    while (!over()) {
      if (!online()) { await wait(null); continue }
      let how
      try {
        how = await once()
      } catch {
        if (over()) break
        how = 'dropped'
      }
      if (over()) break
      if (how === 'again' || how === 'stale' || how === 'offline') continue
      // Leave room for a request timeout within the recovery minute.
      const delay = backoff(attempt, 40000)
      await wait(attempt ? delay * (0.8 + 0.2 * Math.random()) : delay)
      attempt += 1
    }
  }

  // ------------------------------------------------------------------ the election: one line per browser
  /** Join the election (`steal`: take the lock from a leader that said nothing too long). */
  function join(steal = false) {
    if (stopped || asleep || joining) return
    const locks = env.navigator && env.navigator.locks
    const ticket = new AbortController()
    joining = ticket
    let mine = false             // this ticket's turn as leader is running
    const turn = async () => {
      mine = true
      leading = true
      heard()
      beatOn()
      try {
        await new Promise((resolve) => {
          resign = resolve
          lead().then(resolve, resolve)
        })
      } finally {
        mine = false
        leading = false
        resign = null
        beatOff()
        heard()
      }
    }
    const ended = () => {
      if (joining === ticket) joining = null
      if (!mine) return
      // the lock was taken from this tab while it led (another tab heard nothing from it): it stops and follows
      generation += 1
      if (resign) resign()
      cut('taken')
      endPause()
      join()
    }
    if (!locks || typeof locks.request !== 'function') {
      turn().then(ended, ended)
      return
    }
    if (!steal) tell({ ask: true })            // the leader answers with its cursor
    heard()
    locks.request(channelName, steal ? { steal: true } : { signal: ticket.signal }, turn).then(ended, ended)
  }
  function leave() {
    generation += 1
    if (joining) joining.abort()
    joining = null
    if (resign) resign()
    cut(stopped ? 'stop' : 'sleep')
    endPause()
    beatOff()
    heard()
  }

  // ------------------------------------------------------------------ sleeping, waking, the network
  function wake() {
    if (stopped || !asleep) return
    asleep = false
    woke = true
    join()                       // its own line from its cursor, or the leader's answer with the browser's
  }
  function sleep() {
    if (stopped || asleep) return
    asleep = true
    leave()
  }
  function onVisibility() {
    const hidden = env.document && env.document.visibilityState === 'hidden'
    if (hidden) {
      if (hiddenTimer === null) hiddenTimer = env.setTimeout(() => { hiddenTimer = null; sleep() }, hiddenMs)
      return
    }
    if (hiddenTimer !== null) { env.clearTimeout(hiddenTimer); hiddenTimer = null }
    if (asleep) { wake(); return }
    // a phone that slept may hold a dead line: connect again at once when it has said nothing for too long
    if (leading && controller && env.now() - lastByte > staleMs) cut('stale')
  }
  function onOnline() {
    endPause()
  }
  function onOffline() {
    cut('offline')
  }

  const listen = (target, event, fn) => {
    if (!target || typeof target.addEventListener !== 'function') return
    target.addEventListener(event, fn)
    cleanups.push(() => target.removeEventListener(event, fn))
  }
  listen(env.document, 'visibilitychange', onVisibility)
  listen(env.target, 'online', onOnline)
  listen(env.target, 'offline', onOffline)

  function stop() {
    if (stopped) return
    stopped = true
    if (hiddenTimer !== null) env.clearTimeout(hiddenTimer)
    hiddenTimer = null
    leave()
    for (const fn of cleanups.splice(0)) fn()
    if (channel) { channel.onmessage = null; try { channel.close() } catch { /* already closed */ } }
    for (const s of subscribers) s.scheduler.stop()
    subscribers.clear()
  }

  if (env.document && env.document.visibilityState === 'hidden') onVisibility()
  join()

  return {
    person, business,
    awaitingCursor: () => !cursorStore.has(key),
    subscribe(kinds, reread, invalidate, chat = null) {
      if (stopped) return () => {}
      const entry = { kinds: new Set(kinds || []), chat, scheduler: scheduler(() => reread(), env, gatherMs, spacingMs, invalidate) }
      subscribers.add(entry)
      return () => { entry.scheduler.stop(); subscribers.delete(entry) }
    },
    stop,
    /** For tests and the journey: whether this tab holds the line now, and whether it sleeps. */
    status: () => ({ leading, asleep, stopped, open: !!controller }),
  }
}
