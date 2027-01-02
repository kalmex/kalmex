// One outgoing item. Everything the person sends (a message, a retry, a Stop) is ONE outbox item
// with a `kind`
// and a `target`, living by the one table LIFE (requestStream.js). This module holds, as data and pure functions:
//   KINDS          the kinds table: route, id, lane and the two stream facts of each kind
//   HTTP_ANSWERS   what each answer of each route is (equal to the contract's `screen_answers`)
//   factsOf        the two facts read from the stream's state: witnessed, settled
//   lookOf         what the person sees of one item: one anchor, its line and its buttons
//   failedRowLook, answerStopLook   the look of each place that posts: its item's look,
//                  else the place's idle controls; the column draws a posting control only from one of these
//   pressOf        what a press of a control of a place does, read from the place's look
//   kindOf         the kind of a stored item (items stored by an earlier version have only an `origin`)
// No React, no storage, no network: the outbox moves items, the column draws `lookOf`.
/** The line names `lookOf` gives, and their text keys (the column's words, its own text file or the shell's). */
export const WORDS = Object.freeze({
  sending: 'hud.chat2.sending', notSent: 'hud.chat2.notSent', noReply: 'hud.chat2.noReply', waitingReply: 'hud.chat2.waitingReply',
  stopFailed: 'hud.chat2.stopFailed', usageUnavailable: 'hud.chat2.usageUnavailable',
})

/** The kinds table : `factsOf` reads the facts by these names. */
export const KINDS = Object.freeze({
  message: Object.freeze({ id: 'new request id', route: 'send.person', lane: 'requests', target: 'none',
    witnessed: 'received' }),
  retry: Object.freeze({ id: 'new request id, one live per failed request', route: 'send.retry', lane: 'requests',
    target: 'failed request', witnessed: 'received' }),
  stop: Object.freeze({ id: 'stop:<answer>', route: 'stop', lane: 'own per target', target: 'answer',
    witnessed: 'never' }),
})

// ------------------------------------------------------------------ the HTTP answers (`screen_answers`)

const row = (status, reason, event, adopted) => Object.freeze({ status, reason, event, ...(adopted ? { adopted } : {}) })
const WRITERS = [['2xx', 'writer started', 'started'], ['2xx', 'writer alive', 'alive'], ['2xx', 'writer null', 'ended']]
// the rows every route of the record shares (the route's ANSWERS, the gateway, no answer); `over` changes some events
function recordRows(ok, over = {}, adopted = null) {
  // 503 usage_unavailable (the ledger cannot count the trip's call): final; a send route gives it its own
  // event (`unavailable`: its own line), Stop never reserves (listed as final)
  const rows = [...ok, ['2xx', 'other', 'foreign'], [503, 'usage_unavailable', 'final'], [503, 'try_again', 'again'],
    ['5xx', 'any', 'again'], [408, 'any', 'again'],
    ['none', 'any', 'again'], [429, 'busy', 'busy'], [429, 'any', 'busy'], [409, 'already_answered', 'final'],
    [409, 'request_conflict', 'final'], [409, 'model_not_allowed', 'final'], [409, 'not_now', 'final'],
    [409, 'flow_off', 'final'], [409, 'any', 'final'],
    [404, 'unavailable', 'final'], [404, 'any', 'final'], [403, 'any', 'final'], [401, 'signed_out', 'final'],
    [401, 'any', 'final'], [400, 'any', 'final'], [422, 'invalid', 'final'], [422, 'any', 'final'], [413, 'any', 'final'],
    [410, 'any', 'final'], ['other', 'any', 'again']]
  return Object.freeze(rows.map(([s, r, e]) => row(s, r, over[`${s} ${r}`] || e, adopted && [403, 404].includes(s) ? adopted : null)))
}
export const HTTP_ANSWERS = Object.freeze({
  reason_field: Object.freeze({ 'send.person': 'detail', 'send.retry': 'detail', stop: 'detail' }),
  routes: Object.freeze({
    'send.person': recordRows(WRITERS, { '503 usage_unavailable': 'unavailable' }, 'stranger'),
    'send.retry': Object.freeze({ same_as: 'send.person' }),
    stop: recordRows([['2xx', 'object', 'ended']], { '409 not_now': 'already' }),
  }),
})

export function rowsOf(route) {
  const spec = HTTP_ANSWERS.routes[route]
  return Array.isArray(spec) ? spec : HTTP_ANSWERS.routes[spec.same_as]
}

const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)

/** The reason of an answer: the 2xx body's shape, or the error body's `detail`. */
export function reasonOf(route, status, body, id) {
  if (status >= 200 && status < 300) {
    if (route === 'stop') return isObject(body) ? 'object' : 'other'
    if (!isObject(body) || body.request_id !== id || !('writer' in body)) return 'other'
    if (body.writer === null) return 'writer null'
    return ['started', 'alive'].includes(body.writer) ? `writer ${body.writer}` : 'other'
  }
  const value = isObject(body) ? body[HTTP_ANSWERS.reason_field[route]] : null
  return typeof value === 'string' ? value : null
}

/** The table event one answer is for an item of this route: the row of the status and the reason, then the status
 *  with `any`, then `5xx`, then `other`. `adopted`: a request this screen only watched. */
export function answerEvent(route, { status, body } = {}, { id, adopted = false } = {}) {
  const rows = rowsOf(route)
  const s = typeof status === 'number' ? status : null
  const pick = (st, reason) => rows.find(r => r.status === st && r.reason === reason)
  let found
  if (s === null) found = pick('none', 'any')
  else {
    const two = s >= 200 && s < 300
    const reason = reasonOf(route, s, body, id)
    found = (two ? pick('2xx', reason) : (reason !== null && pick(s, reason)) || pick(s, 'any')) ||
      (s >= 500 && s < 600 ? pick('5xx', 'any') : null) || pick('other', 'any')
  }
  return adopted && found.adopted ? found.adopted : found.event
}

// ------------------------------------------------------------------ the item, its kind and its facts

/** The kind of a stored or new item: its own `kind`, else from its origin (items stored by an earlier version); null
for an
 *  origin no kind has (the item is dropped when read). */
export function kindOf(item) {
  if (item && Object.hasOwn(KINDS, item.kind)) return item.kind
  const origin = item ? item.origin : undefined
  if (origin === 'retry') return 'retry'
  if (origin === undefined || origin === null || origin === 'person') return 'message'
  return null
}

export const laneOf = (item) => (KINDS[item.kind]?.lane === 'requests' ? 'requests' : `${item.kind}:${item.target}`)

// The Stop of an answer still being written targets `answer:<request id>` (it posts to the request's stop route,
// requestStream.js)
export const ANSWER_STOP = 'answer:'
export const answerOfStop = (target) => (typeof target === 'string' && target.startsWith(ANSWER_STOP)
  ? target.slice(ANSWER_STOP.length) : null)

/** The request moved on: an outcome, an answer, or a state other than received. */
export const movedOn = (req) => !!req && !!(req.outcome || req.answer || (req.state && req.state !== 'received'))

/** The two facts of one item, read from the stream's state by the names of the kinds table. */
export function factsOf(item, state) {
  const kind = KINDS[item.kind] || KINDS.message
  return { witnessed: kind.witnessed === 'received' && !!state?.requests?.[item.id]?.receivedSeq,
    settled: movedOn(state?.requests?.[item.kind === 'stop' ? answerOfStop(item.target) : item.id]) }
}

// ------------------------------------------------------------------ what the person sees of an item

const look = (anchor, line, buttons = [], extra = {}) => ({ anchor, line, buttons, ...extra })
const failedLook = (anchor, line, item, extra = {}) => look(anchor, line, ['retry', 'remove'], { cause: item.reason, ...extra })
const held = (item) => item.status === 'waiting' || item.status === 'sent'

/** One item's look : { anchor, line, buttons, disabled, cause } or null
 *  (the stream draws the rest). Anchors: `outbox` (its own row at the end of the column), `row` (its request's row),
 *  `answer` (the answer being written). `cause`: why a failed item failed (`refused`, `unreachable`, `no_reply`). */
export function lookOf(item, state) {
  if (!item) return null
  const shown = !!state?.requests?.[item.id]?.receivedSeq
  const words = !!state?.live?.[item.id]
  const witnessed = !!item.witnessed || factsOf(item, state).witnessed
  const removed = item.status === 'removed'
  if (item.kind === 'stop') {
    // The Stop of an answer still being written: drawn disabled while on its way; once the
    // record holds the answer ("Stopped." in its words) nothing of it is drawn
    const req = state?.requests?.[answerOfStop(item.target)]
    if (!req || movedOn(req)) return null
    const sent = look('answer', null, ['stop'], { disabled: true })
    if (removed) return item.end === 'ended' ? sent : null
    return item.status === 'failed' ? look('answer', 'stopFailed', ['stop'], { cause: item.reason }) : sent
  }
  // a message or a retry
  // a 2xx writer null (`ended`): the request ended; the stream draws it, or it is older than the replay
  if (removed) return item.end === 'person' && shown ? look('row', null) : null
  // The ledger could not count it (503 usage_unavailable): nothing was stored or sent; its own plain line
  const unavailable = item.reason === 'usage_unavailable'
  if (witnessed && shown) {
    return item.status === 'failed' ? failedLook('row', unavailable ? 'usageUnavailable' : 'noReply', item)
      : look('row', words ? null : 'waitingReply')
  }
  if (held(item)) return look('outbox', 'sending', ['remove'])
  return failedLook('outbox', unavailable ? 'usageUnavailable' : item.confirmed || witnessed ? 'noReply' : 'notSent', item)
}

/** The live retry item that names a failed request (one press, one retry). */
export const liveRetryOf = (rid, live = []) => live.find(i => i.kind === 'retry' && i.target === rid) || null

// ------------------------------------------------------------------ the places that post
// A control that posts (the stream's Retry, Stop) is drawn only from the look of its place:
// the look of the place's item, else the place's idle look (its controls offered again) when the stream offers the
// place and it has no item, or its item's look is none (an end the person or the stream decided). `out` is the
// outbox's view, { live, ended }. Every look of a place carries `of`, its item (or null), for `pressOf`.

const IDLE = Object.freeze({ row: ['retryRequest'], answer: ['stop'] })
const idle = (anchor, of) => ({ anchor, line: null, buttons: [...IDLE[anchor]], idle: true, of })
const NONE = Object.freeze({ live: [], ended: [] })
const pick = (out, test) => (out || NONE).live.find(test) || [...(out || NONE).ended].reverse().find(test) || null
const placed = (l, of) => ({ ...l, of })

/** The stream's failed line of a request (`offered`: it failed, it is mine and has words): while a live retry item names it,
 *  nothing (that item draws itself, one press one retry); else Retry, a NEW request of origin retry. */
export function failedRowLook(req, out, offered) {
  if (!offered) return null
  const of = liveRetryOf(req.id, (out || NONE).live)
  return of ? { anchor: 'row', line: null, buttons: [], of } : idle('row', null)
}

/** The Stop of an answer still being written (`offered`: mine, its words stream, no outcome): its Stop item's look,
 *  else Stop.*/
export function answerStopLook(rid, state, out, offered) {
  if (!offered) return null
  const of = pick(out, i => i.kind === 'stop' && i.target === ANSWER_STOP + rid)
  const own = lookOf(of, state)
  return own ? placed(own, of) : idle('answer', of)
}

/** The look of a request's own item at its row (the live item of that id, else the ended one). */
export function rowLook(rid, state, out) {
  const of = pick(out, i => i.id === rid)
  const own = lookOf(of, state)
  return own?.anchor === 'row' ? placed(own, of) : null
}

/** The items drawn at their own outbox row (their request is not in the stream). */
export const outboxLooks = (state, out) => [...(out || NONE).live, ...(out || NONE).ended]
  .map(i => [i, lookOf(i, state)]).filter(([, l]) => l?.anchor === 'outbox').map(([i, l]) => placed(l, i))

/** What a press of `button` drawn by a place's look does: nothing when the look does not give it (or gives it
 *  disabled); the same id again for a failed Stop (the server sees one Stop);
 *  else a new item (`again`: the place's earlier item ended, by the person or the stream, and its id may be used
 *  again: a Stop's id is its answer's). */
export function pressOf(placeLook, button) {
  if (!placeLook || placeLook.disabled || !placeLook.buttons.includes(button)) return null
  const of = placeLook.of
  if (of && of.status === 'failed') return { resend: of.id }
  if (of && held(of)) return null
  return { send: true, again: of?.status === 'removed' }
}
