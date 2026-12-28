// The new chat's one stream (brain redesign B3, CONTRACT 2.1 and 2.4): GET /brain/v2/chats/{cid}/stream?after=<cursor>,
// read with fetch (never EventSource: a sign-in token never rides in a URL).
//
// The reader keeps the chat's cursor (the seq of the newest durable event applied). It reconnects by itself:
//   - after a dropped connection, with back-off 1, 2, 4, 5, 5 ... seconds, and at once when the browser says it is
//     online again;
//   - after 45 seconds without a byte (the stall rule: a proxy can hold a dead connection open);
//   - at once on `again` (the server's window ended) and on a gap in a text frame.
// Every reconnect asks for ?after=<cursor>: the server replays every durable event after it, then the words being
// written, whole, at offset 0; the state applies only what lies beyond what it shows, so nothing shows twice and
// nothing is lost. Sending is separate (POST .../requests, idempotent on the message id): a message sent while
// offline stays in the outbox and is posted when the connection returns; a repeat makes no second model call.

import { parseEvents, backoff } from '../../lib/sseFrames.js'
import { observeReplay } from '../orb/replaySignal.js'
import { initialState, isForgetEvent, reduce } from './requestState.js'
import { OUTBOX_PREFIX } from '../../lib/keptOutbox.js'
import { isUnavailable } from '../../lib/chatOutcome.js'
import { KINDS, OWNER_DEFAULTS, answerEvent, answerOfStop, factsOf, kindOf, laneOf, movedOn, tapIdOf } from './outgoing.js'

export const STALL_MS = 45000

/** Follow one chat. `getState()` / `setState(state)` hold the reducer's state (the cursor lives in it).
 *  `onStatus('live' | 'reconnecting')`. `onReady(newest)`: the stream's first frame names the chat's newest event
 *  (0: the runtime holds nothing of this chat). `onCurrent(false | true)`: the chat is being read again from zero after a
 *  fact was forgotten, and the moment that read has caught up. Returns stop(). */
export function followChat({ backend, cid, getState, setState, onStatus = () => {}, onReady = () => {}, onCurrent = () => {}, sleep = defaultSleep, online = whenOnline,
  now = () => Date.now(), stallMs = STALL_MS } = {}) {
  let stopped = false
  let controller = null
  let attempt = 0
  let outage = null
  let replayed = 0                  // the newest forget the chat was already read again for: never twice for one forget
  let replaying = false             // a forget made this screen read the chat again from zero, and that read is not over
  const rememberReplay = observeReplay()

  async function once() {
    controller = new AbortController()
    const connection = controller
    const signal = connection.signal
    let last = now()
    let stall = null
    const watch = () => {
      stall = setTimeout(() => {
        if (now() - last >= stallMs) connection.abort()
        else watch()
      }, Math.max(1000, stallMs - (now() - last)))
    }
    watch()
    try {
      const after = getState().cursor || 0
      let boundary = -1             // the newest event of the chat when this connection opened (the ready frame)
      const response = await backend.request(`/brain/v2/chats/${cid}/stream?after=${after}`, { signal })
      if (!response.ok) {
        const error = new Error(`stream ${response.status}`)
        error.status = response.status
        throw error
      }
      let connected = false
      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) return 'ended'
        if (!connected) {
          connected = true
          outage?.abort()
          outage = null
          attempt = 0
          onStatus('live')
        }
        last = now()
        buffer += decoder.decode(value, { stream: true })
        const { events, rest } = parseEvents(buffer)
        buffer = rest
        for (const frame of events) {
          if (frame?.type === 'ready' && Number.isInteger(frame.after)) { boundary = frame.after; onReady(frame.after) }
          // A fact was forgotten that this screen has not shown yet (it streamed in now, or it came while this screen was
          // away): every reply it holds may still carry the fact, so it drops them all and reads the chat again from
          // zero, where the server gives each request without it. An event replayed to a screen that holds nothing
          // (the read from zero itself) is history and drops nothing, and one forget is never replayed twice.
          if (isForgetEvent(frame) && frame.seq > replayed && ((boundary >= 0 && frame.seq > boundary) || (after > 0 && frame.seq > after))) {
            const empty = initialState()
            rememberReplay(empty, null)
            setState(empty)
            replaying = true
            replayed = frame.seq
            onCurrent(false)
            return 'again'
          }
          const { state, gap } = reduce(getState(), frame)
          rememberReplay(state, frame)
          if (state !== getState()) setState(state)
          else if (frame?.type === 'again' && frame.seq === undefined) return 'again'
          if (gap) return 'gap'
          // the replay is over when the cursor reached the newest event, or a word frame came (the durable ones come first)
          if (replaying && boundary >= 0 && (getState().cursor >= boundary || (frame?.type !== 'ready' && !Number.isInteger(frame?.seq)))) {
            replaying = false
            onCurrent(true)
          }
        }
      }
    } finally {
      clearTimeout(stall)
      connection.abort()
    }
  }

  ;(async () => {
    while (!stopped) {
      let how
      try {
        how = await once()
      } catch (error) {
        if (stopped) return
        // a 401 that is still here is no refusal: the sign-in could not be checked (backend/backendClient.js)
        if (error && (isUnavailable(error) || error.status === 409 || error.status === 403)) {
          outage?.abort()
          onStatus('closed', error.status)
          return
        }
        how = 'dropped'
      }
      if (stopped) return
      if (how === 'again' || how === 'gap') continue
      // One grace period across retries. Only a stream that delivers bytes ends the outage.
      if (!outage) {
        outage = new AbortController()
        const { signal } = outage
        sleep(3000, signal).then(() => { if (!signal.aborted) onStatus('reconnecting') })
      }
      // Release the losing timer or online listener before the next attempt.
      const retry = new AbortController()
      controller = retry
      await Promise.race([sleep(backoff(attempt), retry.signal), online(retry.signal)])
      retry.abort()
      attempt += 1
    }
  })()

  return () => {
    stopped = true
    outage?.abort()
    if (controller) controller.abort()
  }
}


/** A new message id the screen makes (it is the request's id and its turn's id). */
export function newRequestId() {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID()
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, ch => {
    const r = Math.random() * 16 | 0
    return (ch === 'x' ? r : (r & 0x3 | 0x8)).toString(16)
  })
}


// send.person carries a confirmation reference and the decision in the existing message request.
export const SENT_KINDS = Object.freeze([
  'resume', 'session.new', 'thread', 'stream', 'send.person', 'send.retry', 'send.form', 'warm', 'open_items_claim', 'open_items_check', 'open_items_dismiss', 'pictures', 'picture.open', 'picture.remove', 'stop', 'decide', 'result',
  // S18 - WORK-HANDOFF-S1-FIX M1: the read of a request's ledger total once its work answered (useChatRuntime.js)
  'fact.review', 'fact.restore', 'fact.erase',
  'charge', 'repair.connections', 'repair.usage',
  // The model selector reads the current choice, changes it, and dismisses retirement notices.
  'models', 'models.chat', 'models.pick', 'models.unpick', 'models.moves.seen',
  // the sites "open youtube" opens in the press that sends it (openTabs.js)
  'sites',
])

export function requestBody(item) {
  const { id, message, origin, originRef, values, freeMs, pictures } = item
  if (origin === 'form') return { id, message, origin, origin_ref: originRef, values: { choice: values?.choice } }
  if (origin === 'retry') return { id, message, origin, origin_ref: originRef }
  return { id, message, ...(values?.confirmation ? { confirmation: values.confirmation } : {}),
    ...(values?.regenerate ? { regenerate: values.regenerate } : {}),
    ...(values?.askReply ? { ask_reply: values.askReply } : {}),
    ...(values?.opened ? { opened: values.opened } : {}),
    ...(Number.isInteger(freeMs) && freeMs >= 0 && freeMs <= 60000 ? { client_free_ms: freeMs } : {}),
    ...(Array.isArray(pictures) && pictures.length ? { pictures } : {}) }
}

/** The outbox fields of a tap: one id per form per screen, the id of the live tap item of that form in `items` (the
 *  outbox's live items) if one exists, else a new id (no module map: a removed tap's id is never posted again). */
export function formTap({ formId, index, label }, items = []) {
  return { id: tapIdOf(formId, items, newRequestId), kind: 'tap', target: formId, message: label, origin: 'form',
    originRef: formId, values: { choice: index } }
}

export const WARM_GAP_MS = 2000
export function createWarm({ backend, cid, now = () => Date.now() }) {
  let last = -Infinity
  let timer
  // A paste followed by Send should not race the writer for the same snapshot.
  function cancel() {
    clearTimeout(timer)
    timer = undefined
  }
  function schedule() {
    if (!cid || timer !== undefined || now() - last < WARM_GAP_MS) return
    timer = setTimeout(() => { cancel(); void ping() }, 200)
  }
  async function ping() {
    const time = now()
    if (!cid || time - last < WARM_GAP_MS) return
    last = time
    try { await backend.request(`/brain/v2/chats/${cid}/warm`, { method: 'POST' }) } catch { /* Warm is best effort. */ }
  }
  return { ping, schedule, cancel }
}

// ------------------------------------------------------------------ delivery
//
// Fix round 5: one life budget per item, in one place. Every post of any kind (the first send, a send again, a nudge,
// a post after a reload, a post after Retry) is counted against it, and so is every answer of any kind; an item ends,
// within BUDGET.posts posts and BUDGET.lifeMs of the time a screen holds it, removed or failed (with Retry and
// Remove). Its life is the table LIFE (state x event -> next state, action); `advance` is the only code that moves an
// item, and the outbox and `deliver` (Stop, Approve, Reject) move theirs only through it.

/** The life budget of one outbox item, and of one Stop or decision. */
export const BUDGET = Object.freeze({
  posts: 16,               // posts of one item, of any kind, before it is failed
  lifeMs: 10 * 60 * 1000,  // the time a screen holds one item (waiting for an answer, a nudge, the browser to be online)
  takeovers: 2,            // 202 `started` after the item was first confirmed (a dead writer replaced): then failed
  watchMs: 15000,          // watch interval for stream progress, only form taps may nudge
  postMs: 30000,           // a post with no answer for this long has an unknown outcome
  retryAfterMaxMs: 60000,  // a 429's Retry-After is honoured up to this
})
export const WATCH_MS = BUDGET.watchMs
export const TAKEOVERS = BUDGET.takeovers

/** How a post's HTTP status reads (the client's half of the design's table): [what, does it match, the end]. `status`
 *  is null when no answer came (a network drop, the post timed out). The first row that matches decides; no row means
 *  `again` (advance checks whether this kind of item may be sent again). Final only by an
 *  explicit row. A 2xx is only an `answer`: its body says whether it is the route's (`answerKind`). */
export const POST_ENDS = [
  ['an answer (2xx): the body says whether it is the route\'s', (s) => s !== null && s >= 200 && s < 300, 'answer'],
  ['the chat is busy, too many messages, or a gateway\'s limit (429): counted, Retry-After honoured',
    (s) => s === 429, 'busy'],
  ['refused for good: bad request, signed out, not the author, not found, conflict or switched off, gone, too large, invalid',
    (s) => [400, 401, 403, 404, 409, 410, 413, 422].includes(s), 'final'],
  ['a timeout or an error of the server or a gateway (5xx, the 503 of a writer still starting included)',
    (s) => s === 408 || (s !== null && s >= 500 && s < 600), 'again'],
  ['no answer (a network drop, the post timed out)', (s) => s === null, 'again'],
]
export const UNKNOWN_END = 'again'

export function classify(status) {
  const s = typeof status === 'number' ? status : null
  const row = POST_ENDS.find(([, match]) => match(s))
  return row ? row[2] : UNKNOWN_END
}

/** The event one post's answer is for the item it carried: the row of its route in `HTTP_ANSWERS` (outgoing.js, the
 *  contract's `screen_answers`) by status and reason. A request's 2xx is the route's answer only when its body names
 *  the item's id and its writer (`started`, `alive`, or null: the request already ended); anything else (a wifi
 *  sign-in page, a proxy's page) is `foreign`. A call's 2xx (Stop, a decision) is its answer when its body is a JSON
 *  object (`call` names B3's Stop route for `deliver`). A 403 or 404 on a request this screen only watched (`adopted`)
 *  is `stranger`: its author's screen watches it. */
export function answerKind(answer = {}, { id, adopted = false, call = false, kind = 'message' } = {}) {
  const route = call ? 'stop' : (KINDS[kind] || KINDS.message).route
  return answerEvent(route, answer, { id, adopted })
}

/** The life of one item: LIFE[state][event] = [next state, action]. An event a state has no row for changes nothing.
 *  States: waiting (not confirmed: posted with back-off), sent (confirmed: watched, nudged after watchMs without
 *  progress), failed (drawn with Retry and Remove), removed (gone; never posted or watched again by this screen).
 *  Events: due (its time to be posted came; the budget is checked first and turns it into `spent` or `dead`), tick
 *  (time passed; only the time budget is checked), the answers of `answerKind`, the stream's facts (witnessed,
 *  settled, superseded), progress (words came), retry and remove (the person). `witnessed` also sets the item's flag
 *  `witnessed` (stored; its words become "No reply came" once it fails); `confirmed` stays the HTTP's. */
const ON_ANSWER = {
  started: ['sent', 'confirm'], alive: ['sent', 'confirm'], ended: ['removed', 'forget'],
  foreign: ['waiting', 'later'], busy: ['waiting', 'later'], again: ['waiting', 'later'],
  final: ['failed', 'refused'], stranger: ['removed', 'forget'], unavailable: ['failed', 'refused'],
  already: ['removed', 'forget'], gone: ['removed', 'forget'],
}
// B5-OUT1: the stream's facts (P4A-SPEC 4 "One outgoing item"): `witnessed` (the server has it), `settled` (B3's
// `moved`: its effect is shown), `superseded` (its target closed by something else). A fact read again changes nothing.
const ON_FACT = { settled: ['removed', 'forget'], superseded: ['removed', 'forget'] }
const ON_END = { ...ON_FACT, spent: ['failed', 'spent'], dead: ['failed', 'dead'], remove: ['removed', 'forget'] }
export const LIFE = Object.freeze({
  waiting: Object.freeze({ due: ['waiting', 'post'], ...ON_ANSWER, witnessed: ['sent', 'watch'], progress: ['waiting', 'none'], ...ON_END }),
  sent: Object.freeze({ due: ['sent', 'post'], ...ON_ANSWER, progress: ['sent', 'watch'], ...ON_END }),
  failed: Object.freeze({ retry: ['waiting', 'fresh'], remove: ['removed', 'forget'], ...ON_FACT }),
  removed: Object.freeze({}),
})
export const ANSWERS = Object.freeze(Object.keys(ON_ANSWER))
export const EVENTS = Object.freeze(['due', 'tick', ...ANSWERS, 'witnessed', 'settled', 'superseded', 'progress', 'spent',
  'dead', 'retry', 'remove'])
/** Why a removed item ended: the event's name (Remove: the person). Kept in memory for the life of the screen. */
export const endOf = (event) => (event === 'remove' ? 'person' : event)

const held = (item) => item.status === 'waiting' || item.status === 'sent'

/** The budget, checked in one place: `spent` (no posts or no time left) or `dead` (TAKEOVERS dead writers), or null. */
function budgetLeft(item, event, budget) {
  if (!held(item)) return null
  if (item.spentMs >= budget.lifeMs) return 'spent'
  if (event === 'tick') return null
  if (item.posts >= budget.posts) return 'spent'
  if (item.confirmed && item.takeovers >= budget.takeovers) return 'dead'
  return null
}

// Only a refusal issued before the writer can start allows one unattended resend.
// A missing reply (including a proxy error) says nothing about a provider call.
const isMessage = item => item.kind === 'message' || item.kind === 'retry'
const PREFLIGHT_WAIT = 30000
// S18.354: the same refusal of a message the database holds: the server let it go, so nobody writes its answer. It is
// sent again at once, under its own id; a writer that does serve answers `alive` and starts nothing.
const HELD_WAIT = 1000

/** One move of one item by LIFE (pure): returns { item, event, action } with a new item. */
export function advance(item, event, { now = 0, budget = BUDGET, retryAfterMs = null, status: http, body } = {}) {
  const next = { ...item }
  if (held(next)) next.spentMs = (next.spentMs || 0) + Math.max(0, now - (next.mark ?? now))
  next.mark = now
  if (event === 'due' || event === 'tick') {
    const out = budgetLeft(next, event, budget)
    if (out) event = out
    else if (event === 'tick') return { item: next, event, action: 'none' }
  }
  if (isMessage(next) && held(next)) {
    if (event === 'due' && next.status === 'sent') {
      // Watch the stream until the deadline. A nudge could take over a paid writer.
      next.nextAt = now + budget.lifeMs - next.spentMs
      return { item: next, event, action: 'watch' }
    }
    if (event === 'due' && next.posts && !next.retryable) event = 'spent'
    if (event === 'again' || event === 'foreign') {
      if (http === 503 && ['auth_unavailable', 'try_again'].includes(body?.detail) && next.posts === 1) {
        next.letGo = body.detail === 'try_again'     // the record's own refusal, after it looked at the message
        retryAfterMs = next.witnessed && next.letGo ? HELD_WAIT : PREFLIGHT_WAIT
        event = 'busy'
      } else event = 'spent'
    }
    if (event === 'witnessed' && next.status === 'waiting' && next.letGo) {
      next.witnessed = true
      next.nextAt = Math.min(next.nextAt, now + HELD_WAIT)
      return { item: next, event, action: 'watch' }
    }
    if (event === 'busy' && !(next.letGo && next.posts === 1) && (next.confirmed || next.witnessed)) {
      // the second sending met a busy chat: the message is known, so it is watched, whichever came first
      event = next.status === 'sent' ? 'progress' : next.posts > 1 ? 'witnessed' : 'spent'
    }
    if (event === 'busy' || event === 'due') next.retryable = event === 'busy'
    if (event === 'due') next.letGo = false
  }
  if (event === 'witnessed' && next.status !== 'removed') next.witnessed = true
  const row = (LIFE[next.status] || {})[event]
  if (!row) return { item: next, event, action: 'none' }
  const [status, action] = row
  next.status = status
  if (action === 'post') next.posts = (next.posts || 0) + 1
  else if (action === 'confirm') {
    if (event === 'started' && next.confirmed) next.takeovers = (next.takeovers || 0) + 1
    next.confirmed = true
    next.streak = 0
    next.nextAt = now + budget.watchMs
  } else if (action === 'later') {
    const streak = next.streak || 0
    const asked = event === 'busy' && retryAfterMs > 0 ? Math.min(retryAfterMs, budget.retryAfterMaxMs) : 0
    next.streak = streak + 1
    next.nextAt = now + Math.max(backoff(streak), asked)
  } else if (action === 'watch') next.nextAt = now + budget.watchMs
  // B5-P3B-2: `unavailable` (503 usage_unavailable) is refused like `final`, with its own cause (its own line)
  else if (action === 'refused') next.reason = event === 'unavailable' ? 'usage_unavailable' : 'refused'
  else if (action === 'spent') next.reason = next.confirmed || next.witnessed ? 'no_reply' : 'unreachable'
  else if (action === 'dead') next.reason = 'no_reply'
  else if (action === 'fresh') {
    Object.assign(next, { posts: 0, spentMs: 0, takeovers: 0, confirmed: false, streak: 0, reason: undefined, nextAt: now })
  }
  return { item: next, event, action }
}

/** What the person can do with an item the screen draws from the outbox (not shown by the stream: "Sending", "Not
 *  sent", "No reply came"; shown by the stream and failed: "No reply came"). A held item the stream shows is drawn
 *  "Waiting for the reply" and ends within the budget's time. */
export function itemActions(item) {
  if (!item) return []
  if (item.status === 'failed') return ['retry', 'remove']
  if (held(item)) return ['remove']
  return []
}

/** A Retry-After header (seconds or an HTTP date) in milliseconds, or null. */
export function retryAfterMs(value, nowMs = Date.now()) {
  if (value === null || value === undefined || value === '') return null
  const text = String(value).trim()
  if (/^\d+(\.\d+)?$/.test(text)) return Math.round(Number(text) * 1000)
  const at = Date.parse(text)
  return Number.isNaN(at) ? null : Math.max(0, at - nowMs)
}

function defaultSleep(ms, signal) {
  return new Promise(resolve => {
    const timer = setTimeout(resolve, ms)
    if (signal) signal.addEventListener('abort', () => clearTimeout(timer), { once: true })
  })
}

function whenOnline(signal) {
  if (typeof window === 'undefined' || !window.addEventListener) return new Promise(() => {})
  return new Promise(resolve => window.addEventListener('online', () => resolve(), { once: true, signal }))
}

function browserOffline() {
  return typeof navigator !== 'undefined' && navigator.onLine === false
}

function browserStorage() {
  try {
    const s = globalThis.localStorage
    s.getItem('kalmex.probe')
    return s
  } catch {
    return null
  }
}

/** One post and its answer: { status, body, retryAfterMs }. No answer within `ms` (the post or the read of its body
 *  hangs) is no answer: status null. */
async function answerOf(backend, path, init, { sleep, ms, now }) {
  const call = new AbortController()
  const timer = new AbortController()
  const late = sleep(ms, timer.signal).then(() => { call.abort(); return { status: null, body: null, retryAfterMs: null } })
  const asked = (async () => {
    try {
      const response = await backend.request(path, { ...init, signal: call.signal })
      let body = null
      if (response && typeof response.json === 'function') {
        try { body = await response.json() } catch { body = null }
      }
      const header = response && response.headers && typeof response.headers.get === 'function' ? response.headers.get('Retry-After') : null
      return { status: response ? response.status : null, body, retryAfterMs: retryAfterMs(header, now()) }
    } catch {
      return { status: null, body: null, retryAfterMs: null }
    }
  })()
  try {
    return await Promise.race([asked, late])
  } finally {
    timer.abort()
  }
}

/** One idempotent call the chat makes besides sending (Stop, Approve, Reject), with the same budget and the same
 *  table: posted again with back-off while its outcome is unknown. Resolves 'sent' or 'failed' (the screen draws a
 *  line for it). */
export async function deliver({ backend, path, init, sleep = defaultSleep, online = whenOnline, offline = browserOffline,
  now = () => Date.now(), budget = BUDGET }) {
  let item = { id: path, status: 'waiting', posts: 0, spentMs: 0, takeovers: 0, confirmed: false, streak: 0, mark: now(), nextAt: now() }
  const move = (event, info = {}) => {
    const moved = advance(item, event, { now: now(), budget, ...info })
    item = moved.item
    return moved.action
  }
  for (;;) {
    move('tick')
    if (!held(item)) break
    const away = offline()
    if (away || now() < item.nextAt) {
      const left = budget.lifeMs - item.spentMs
      const stop = new AbortController()
      await Promise.race(away ? [sleep(left, stop.signal), online()] : [sleep(Math.min(item.nextAt - now(), left), stop.signal)])
      stop.abort()
      continue
    }
    if (move('due') !== 'post') continue
    const answer = await answerOf(backend, path, init, { sleep, ms: budget.postMs, now })
    move(answerKind(answer, { call: true }), answer)
  }
  return item.status === 'removed' ? 'sent' : 'failed'
}

// what of an item is kept in this browser's storage (its words, and its budget, so a reload never starts a new one)
const KEPT = ['id', 'kind', 'target', 'message', 'origin', 'originRef', 'values', 'freeMs', 'approve', 'always', 'status', 'reason',
  'adopted', 'confirmed', 'witnessed', 'posts', 'spentMs', 'takeovers', 'retryable', 'letGo', 'pictures']
const count = (v) => (Number.isFinite(v) && v >= 0 ? v : 0)

/** The outbox: every outgoing item of this screen (a message, a retry, a tap, a Stop, a decision; P4A-SPEC 4 "One
 *  outgoing item") from the moment it is sent until it ends (LIFE), so the screen can always draw it. Requests of the
 *  chat the stream shows waiting for their words are held too (sent from another tab or before a reload). The items
 *  are kept in this browser's storage per chat with their budget, so a reload draws them and goes on with the budget
 *  they have left. The requests lane posts in order, one at a time; Stop and a decision have a lane per target, so
 *  they never wait behind a message. `onChange(items, item)` gets every change; the screen draws from `snapshot()`
 *  (the live items and the ended ones, each with its end, for the life of the screen), read through `subscribe`, so
 *  it keeps no copy of its own (B5-OUT2). An item ended by its 2xx whose effect the stream has not shown within
 *  `streamWaitMs` is marked `late` (a Stop or a decision: its look then says so with a reload hint, L2). */
export function createOutbox({ backend, cid, business = null, sleep = defaultSleep, online = whenOnline, onChange = () => {},
  offline = browserOffline, now = () => Date.now(), storage = browserStorage(), budget = BUDGET,
  streamWaitMs = OWNER_DEFAULTS.streamWaitMs }) {
  const key = `${OUTBOX_PREFIX}${cid}`
  const items = []
  const done = new Map()       // id -> the item as it ended, with its `end`: never posted or held again by this screen
  const lanes = new Map()      // lane -> { running, poke }
  const listeners = new Set()  // the screens drawing this outbox (subscribe)
  let view = Object.freeze({ live: [], ended: [] })
  let stopped = false

  function readStored() {
    if (!storage) return []
    try {
      const list = JSON.parse(storage.getItem(key) || '[]')
      return Array.isArray(list) ? list.filter(i => i && typeof i.id === 'string' && typeof i.message === 'string'
        && kindOf(i) && (!i.kind || Object.hasOwn(KINDS, i.kind))) : []          // a kind an earlier version kept has no way to be sent any more
    } catch {
      return []
    }
  }

  function save(removed) {
    if (!storage) return
    try {
      // the business is written beside the words, so that losing it forgets them (lib/keptOutbox.js)
      const mine = new Map(items.map(i => [i.id, { ...Object.fromEntries(KEPT.map(k => [k, i[k]])), ...(business ? { business } : {}) }]))
      // another tab's items stay; this tab's are written as they stand now
      const kept = readStored().filter(i => !mine.has(i.id) && i.id !== removed)
      const all = [...kept, ...mine.values()]
      if (all.length) storage.setItem(key, JSON.stringify(all))
      else storage.removeItem(key)
    } catch { /* private mode or full: the screen still draws from memory */ }
  }

  // the view the screen draws: a new object on every change, the same object between changes
  function refresh() {
    view = Object.freeze({ live: items.map(i => ({ ...i })), ended: [...done.values()].map(i => ({ ...i })) })
    for (const listener of [...listeners]) listener()
  }

  function changed(item, removed) {
    save(removed)
    refresh()
    onChange(items.map(i => ({ ...i })), item ? { ...item } : null)
  }

  // L2: a Stop or a decision ended by its 2xx waits for the stream to show its effect; past streamWaitMs it is late
  function watchLate(id) {
    sleep(streamWaitMs).then(() => {
      const ended = done.get(id)
      if (stopped || !ended || ended.late || ended.end !== 'ended') return
      done.set(id, { ...ended, late: true })
      refresh()
      onChange(items.map(i => ({ ...i })), null)
    })
  }

  function wake() {
    for (const lane of lanes.values()) if (lane.poke) { const go = lane.poke; lane.poke = null; go() }
  }

  /** The one place an item of this outbox moves (LIFE through `advance`). Returns the action. */
  function move(item, event, info = {}) {
    if (!items.includes(item)) return 'none'
    const before = [item.status, item.witnessed]
    const { item: next, action, event: happened } = advance(item, event, { now: now(), budget, ...info })
    Object.assign(item, next)
    if (action === 'none' && next.status === before[0] && next.witnessed === before[1]) return action
    if (next.status === 'removed') {
      items.splice(items.indexOf(item), 1)
      done.set(item.id, { ...item, end: endOf(happened) })
      changed(null, item.id)
      if (happened === 'ended' && ['stop', 'decide'].includes(item.kind)) watchLate(item.id)
    } else {
      changed(item)
    }
    wake()
    return action
  }

  function rest(lane, ms, untilOnline) {
    const stop = new AbortController()
    return new Promise(resolve => {
      lane.poke = resolve
      const ends = [sleep(Math.max(0, ms), stop.signal)]
      if (untilOnline) ends.push(online())
      Promise.race(ends).then(resolve, resolve)
    }).finally(() => { stop.abort(); lane.poke = null })
  }

  // where each kind posts (the contract's screen messages)
  function post(item) {
    const timing = { sleep, ms: budget.postMs, now }
    const json = { method: 'POST', headers: { 'Content-Type': 'application/json' } }
    if (item.kind === 'stop' && answerOfStop(item.target)) {
      const pending = items.find(i => i.id === answerOfStop(item.target) && isMessage(i) && i.retryable)
      if (pending) move(pending, 'remove')
      // S18 - WORK-HANDOFF-S3-FIX: the Stop of an answer still being written (screen message stop)
      return answerOf(backend, `/brain/v2/chats/${cid}/requests/${answerOfStop(item.target)}/stop`, { method: 'POST' }, timing)
    }
    if (item.kind === 'stop') return { status: 410 }
    if (item.kind === 'decide') {
      return answerOf(backend, `/brain/v2/approvals/${item.target}/decide`,
        { ...json, body: JSON.stringify({ approve: !!item.approve, click: item.id, ...(item.always ? { always: true } : {}) }) }, timing)
    }
    return answerOf(backend, `/brain/v2/chats/${cid}/requests`, { ...json, body: JSON.stringify(requestBody(item)) }, timing)
  }

  // the items of a lane that may be posted next; the requests lane posts in order: nothing passes an item still waiting
  function nextOf(name) {
    const lane = items.filter(i => held(i) && laneOf(i) === name)
    const first = name === 'requests' ? lane.findIndex(i => i.status === 'waiting') : -1
    return first < 0 ? lane : lane.slice(0, first + 1)
  }

  // one loop per lane posts its items one at a time, each when it is due, and rests until the next is due or runs out
  async function runLane(name) {
    if (!lanes.has(name)) lanes.set(name, { running: false, poke: null })
    const lane = lanes.get(name)
    if (lane.running || stopped) return
    lane.running = true
    try {
      while (!stopped) {
        const mine = () => items.filter(i => held(i) && laneOf(i) === name)
        for (const item of mine()) move(item, 'tick')
        const t = now()
        const away = offline()
        const item = away ? null : nextOf(name).find(i => i.nextAt <= t)
        if (item) {
          if (move(item, 'due') !== 'post') continue
          const answer = await post(item)
          if (stopped) return
          move(item, answerKind(answer, item), answer)
          continue
        }
        const holding = mine()
        if (!holding.length) return
        const due = away ? [] : nextOf(name).map(i => i.nextAt)
        const until = Math.min(...due, ...holding.map(i => t + budget.lifeMs - i.spentMs))
        await rest(lane, until - t, away)
      }
    } finally {
      lane.running = false
    }
  }

  function run() {
    if (stopped) return
    for (const name of new Set(items.filter(held).map(laneOf))) runLane(name)
  }

  function add(fields) {
    const t = now()
    const item = { posts: 0, spentMs: 0, takeovers: 0, confirmed: false, witnessed: false, streak: 0, seen: 0,
      status: 'waiting', mark: t, nextAt: t, ...fields }
    item.kind = kindOf(item)
    if (item.target === undefined || item.target === null) item.target = item.originRef ?? null
    items.push(item)
    return item
  }

  // what was kept before a reload: drawn at once, and delivered with the budget it has left (failed ones stay failed)
  for (const kept of readStored()) {
    if (items.some(i => i.id === kept.id)) continue
    const restored = add({ id: kept.id, kind: kept.kind, target: kept.target, message: kept.message, origin: kept.origin,
      originRef: kept.originRef, values: kept.values, freeMs: kept.freeMs, approve: kept.approve, always: !!kept.always, adopted: !!kept.adopted,
      status: ['waiting', 'sent', 'failed'].includes(kept.status) ? kept.status : 'waiting', reason: kept.reason,
      confirmed: !!kept.confirmed, witnessed: !!kept.witnessed, posts: count(kept.posts), spentMs: count(kept.spentMs),
      takeovers: count(kept.takeovers), retryable: kept.retryable === true, letGo: kept.letGo === true,
      pictures: Array.isArray(kept.pictures) ? kept.pictures.filter(x => typeof x === 'string').slice(0, 5) : undefined })
    // A reload during a POST loses its HTTP reply. Give the stream one response
    // window to show the receipt before offering Retry. Never infer a safe resend.
    if (isMessage(restored) && restored.status === 'waiting' && restored.posts && !restored.retryable) {
      restored.nextAt = now() + budget.postMs
    }
  }
  if (items.length) {
    refresh()
    onChange(items.map(i => ({ ...i })), null)
    run()
  }

  return {
    /** A new item: a message (`message` its words), or with `extra` a retry, a tap, a Stop or a decision. The same id
     *  again (held, or ended on this screen) is not a second item, unless `again` (the look of its place offered it
     *  again: a Stop's id is its work's, `pressOf`). */
    send(message, extra = {}) {
      const { id = newRequestId(), kind, target, origin, originRef, values, freeMs, approve, always, pictures, again = false } = extra
      if (items.some(item => item.id === id) || (done.has(id) && !again)) return id
      done.delete(id)
      const item = add({ id, kind, target, message, origin, originRef, values, freeMs, approve, always, pictures })
      changed(item)
      wake()
      run()
      return item.id
    },
    /** Retry of an item drawn failed: a fresh budget, the same id again (a stored one is taken over by its replay). */
    resend(id) {
      const item = items.find(i => i.id === id)
      if (item) move(item, 'retry')
      run()
    },
    /** Remove: the person takes an item away (the outbox stops posting and holding it). */
    discard(id) {
      const item = items.find(i => i.id === id)
      if (item) move(item, 'remove')
    },
    /** The stream's state, read as facts after every step: for every item the first of superseded, settled,
     *  witnessed that changes it, then words coming in (progress); a fact read again changes nothing. A request
     *  waiting for its words that the outbox does not hold yet is held (confirmed: the record has it; B3).*/
    observe(state) {
      for (const item of [...items]) {
        const facts = factsOf(item, state)
        if (facts.superseded) { move(item, 'superseded'); continue }
        if (facts.settled) { move(item, 'settled'); continue }
        if (facts.witnessed && !item.witnessed) move(item, 'witnessed')
        if (!items.includes(item) || laneOf(item) !== 'requests') continue
        const words = state.live && state.live[item.id] ? String(state.live[item.id].text || '').length : 0
        if (words !== item.seen) {
          item.seen = words
          move(item, 'progress')
        }
      }
      let touched = false
      for (const id of state.order || []) {
        const req = state.requests[id]
        if (!req || done.has(id) || items.some(i => i.id === id)) continue
        // A form can only be replayed with the original choice, stored by the screen that sent it.
        if (movedOn(req) || req.origin === 'form' || req.origin === 'schedule' || typeof req.message !== 'string') continue
        const words = state.live && state.live[id] ? String(state.live[id].text || '').length : 0
        add({ id, message: req.message, origin: req.origin && req.origin !== 'person' ? req.origin : undefined,
          originRef: req.originRef || undefined, status: 'sent', adopted: true, confirmed: true, witnessed: !!req.receivedSeq,
          seen: words, nextAt: now() + budget.watchMs })
        touched = true
      }
      if (touched) changed(null)
      run()
    },
    /** Every live item, as the screen draws them. */
    items: () => items.map(i => ({ ...i })),
    /** The items that ended on this screen, each with its `end` (memory only). */
    ended: () => [...done.values()].map(i => ({ ...i })),
    /** What the screen draws: { live, ended }, the same object until the next change (useSyncExternalStore). */
    snapshot: () => view,
    /** Call `listener` on every change; returns the unsubscribe. */
    subscribe: (listener) => { listeners.add(listener); return () => listeners.delete(listener) },
    /** The messages not confirmed yet. */
    waiting: () => items.filter(i => i.status === 'waiting').map(i => ({ ...i })),
    stop() { stopped = true; wake() },
  }
}
