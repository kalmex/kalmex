// One outgoing item (B5-OUT1, P4A-SPEC 4 "One outgoing item", design: checks b5-outbox-review REVIEW.md, CONTRACT
// 18.32). Everything the person sends (a message, a retry, a tap, a Stop, a decision) is ONE outbox item with a `kind`
// and a `target`, living by the one table LIFE (requestStream.js). This module holds, as data and pure functions:
//   KINDS          the kinds table: route, id, lane and the three stream facts of each kind
//   HTTP_ANSWERS   what each answer of each route is (equal to the contract's `screen_answers`)
//   factsOf        the three facts read from the stream's state: witnessed, settled, superseded
//   lookOf         what the person sees of one item: one anchor, its line and its buttons
// askLook, failedRowLook, approvalLook   the look of each place that posts (B5-OUT2): its item's look,
//                  else the place's idle controls; the column draws a posting control only from one of these
//   pressOf        what a press of a control of a place does, read from the place's look
//   kindOf         the kind of a stored item (items stored before this build have only an `origin`)
// No React, no storage, no network: the outbox moves items, the column draws `lookOf`.
import { formOpen, tapFailedOf, workStoppable } from './requestState.js'

/** Owner-facing defaults: one place each.*/
export const OWNER_DEFAULTS = Object.freeze({
  failedTapLook: 'choices back',            // Q1: a tap's own request failed on the server: the
                                            // choices come back with "That choice did not go through. Choose again."
                                            // ('reply in a message': the fallback before the tap was born whole)
  alreadyLine: true,                        // Q2: "Already answered." / "Already decided.", never "not saved"
  removeWhileSending: true,                 // Q3: a tap still sending has Remove, like a message
  streamWaitMs: 30000,                      // L2: a Stop or a decision answered 2xx that the stream has not shown by
                                            // then says so with a reload hint (nothing stays disabled for good)
})

/** The line names `lookOf` gives, and their text keys (the column's words, P4a's own text file or the shell's). No
 *  work state word is among them: those come from the work record only (workState.js, S18 - WORK-HANDOFF-S1-FIX H1).*/
export const WORDS = Object.freeze({
  sending: 'hud.chat2.sending', choiceSent: 'hud.chat2.choiceSent', notSent: 'hud.chat2.notSent',
  noReply: 'hud.chat2.noReply', waitingReply: 'hud.chat2.waitingReply', alreadyAnswered: 'hud.chat2.alreadyAnswered',
  tapGone: 'hud.chat2.formElsewhere', formFailed: 'hud.chat2.formElsewhere',
  stopFailed: 'hud.chat2.stopFailed', decideFailed: 'hud.chat2.decideFailed', alreadyDecided: 'hud.chat2.alreadyDecided',
  stopNotNow: 'hud.chat2.stopNotNow', stopUnseen: 'hud.chat2.stopUnseen',
  decideGone: 'hud.chat2.decideGone', decideUnseen: 'hud.chat2.decideUnseen',
  tapFailed: 'hud.chat2.tapFailed', usageUnavailable: 'hud.chat2.usageUnavailable',
})

/** The kinds table (P4A-SPEC 4): the facts are named as the spec names them, and `factsOf` reads these names. */
export const KINDS = Object.freeze({
  message: Object.freeze({ id: 'new request id', route: 'send.person', lane: 'requests', target: 'none',
    witnessed: 'received', settled: 'moved', superseded: 'never' }),
  retry: Object.freeze({ id: 'new request id, one live per failed request', route: 'send.retry', lane: 'requests',
    target: 'failed request', witnessed: 'received', settled: 'moved', superseded: 'never' }),
  tap: Object.freeze({ id: "the form's live tap id, else new", route: 'send.form', lane: 'requests', target: 'form',
    witnessed: 'received or answered by own id', settled: 'moved', superseded: 'answered by another id' }),
  stop: Object.freeze({ id: 'stop:<answer>', route: 'stop', lane: 'own per target', target: 'answer',
    witnessed: 'never', settled: 'stopping or ended', superseded: 'never' }),
  decide: Object.freeze({ id: 'click id, new once failed', route: 'decide', lane: 'own per target', target: 'approval',
    witnessed: 'never', settled: 'decided', superseded: 'never' }),
})
const CALLS = ['stop', 'decide']

// ------------------------------------------------------------------ the HTTP answers (P4A-SPEC 4, `screen_answers`)

const row = (status, reason, event, adopted) => Object.freeze({ status, reason, event, ...(adopted ? { adopted } : {}) })
const WRITERS = [['2xx', 'writer started', 'started'], ['2xx', 'writer alive', 'alive'], ['2xx', 'writer null', 'ended']]
// the rows every route of the record shares (the route's ANSWERS, the gateway, no answer); `over` changes some events
function recordRows(ok, over = {}, adopted = null) {
  // B5-P3B-2: 503 usage_unavailable (the ledger cannot count the trip's call): final; a send route gives it its own
  // event (`unavailable`: its own line), the form route and Stop never reserve (listed as final)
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
  reason_field: Object.freeze({ 'send.person': 'detail', 'send.retry': 'detail', 'send.form': 'detail', stop: 'detail', decide: 'code' }),
  routes: Object.freeze({
    'send.person': recordRows(WRITERS, { '503 usage_unavailable': 'unavailable' }, 'stranger'),
    'send.retry': Object.freeze({ same_as: 'send.person' }),
    'send.form': recordRows(WRITERS, { '409 already_answered': 'already', '409 not_now': 'gone',
      '404 unavailable': 'gone', '404 any': 'gone', '410 any': 'gone' }),
    stop: recordRows([['2xx', 'object', 'ended']], { '409 not_now': 'already' }),
    decide: Object.freeze([['2xx', 'object', 'ended'], ['2xx', 'other', 'foreign'], ['5xx', 'any', 'again'], [408, 'any', 'again'],
      ['none', 'any', 'again'], [429, 'any', 'busy'], [409, 'already_decided', 'already'], [409, 'expired', 'gone'],
      [409, 'stopped', 'gone'], [409, 'paused', 'final'], [409, 'failed', 'final'], [409, 'forgotten', 'final'], [409, 'any', 'final'], [404, 'not_found', 'gone'], [404, 'any', 'final'], [403, 'any', 'final'],
      [401, 'any', 'final'], [400, 'any', 'final'], [422, 'any', 'final'], [413, 'any', 'final'], [410, 'any', 'final'],
      ['other', 'any', 'again']].map(([s, r, e]) => row(s, r, e))),
  }),
})

export function rowsOf(route) {
  const spec = HTTP_ANSWERS.routes[route]
  return Array.isArray(spec) ? spec : HTTP_ANSWERS.routes[spec.same_as]
}

const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)

/** The reason of an answer: the 2xx body's shape, or the error body's `detail` (`code` on decide). */
export function reasonOf(route, status, body, id) {
  if (status >= 200 && status < 300) {
    if (CALLS.includes(route)) return isObject(body) ? 'object' : 'other'
    if (!isObject(body) || body.request_id !== id || !('writer' in body)) return 'other'
    if (body.writer === null) return 'writer null'
    return ['started', 'alive'].includes(body.writer) ? `writer ${body.writer}` : 'other'
  }
  const value = isObject(body) ? body[HTTP_ANSWERS.reason_field[route]] : null
  return typeof value === 'string' ? value : null
}

/** The table event one answer is for an item of this route: the row of the status and the reason, then the status
 *  with `any`, then `5xx`, then `other` (P4A-SPEC 4). `adopted`: a request this screen only watched. */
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

/** The kind of a stored or new item: its own `kind`, else from its origin (items stored before B5-OUT1); null for an
 *  origin no kind has (the item is dropped when read). */
export function kindOf(item) {
  if (item && Object.hasOwn(KINDS, item.kind)) return item.kind
  const origin = item ? item.origin : undefined
  if (origin === 'form') return 'tap'
  if (origin === 'retry') return 'retry'
  if (origin === undefined || origin === null || origin === 'person') return 'message'
  return null
}

export const laneOf = (item) => (KINDS[item.kind]?.lane === 'requests' ? 'requests' : `${item.kind}:${item.target}`)

// S18 - WORK-HANDOFF-S3-FIX: one Stop kind for work and for an answer still being written; an answer's Stop item
// targets `answer:<request id>` (it posts to the request's stop route, requestStream.js)
export const ANSWER_STOP = 'answer:'
export const answerOfStop = (target) => (typeof target === 'string' && target.startsWith(ANSWER_STOP)
  ? target.slice(ANSWER_STOP.length) : null)

/** The request moved on: an outcome, an ack, an answer, or a state other than received. */
export const movedOn = (req) => !!req && !!(req.outcome || req.ack || req.answer || (req.state && req.state !== 'received'))

/** The three facts of one item, read from the stream's state by the names of the kinds table. */
export function factsOf(item, state) {
  const kind = KINDS[item.kind] || KINDS.message
  const req = state?.requests?.[item.id]
  const by = item.kind === 'tap' ? state?.requests?.[item.target]?.formAnsweredBy : undefined
  const work = state?.work?.[item.target]
  const approval = state?.approvals?.[item.target]
  const witnessed = { received: !!req?.receivedSeq, 'received or answered by own id': !!req?.receivedSeq || by === item.id,
    never: false }[kind.witnessed]
  const stopped = answerOfStop(item.target)
  const settled = { moved: movedOn(req), 'stopping or ended': stopped ? movedOn(state?.requests?.[stopped])
    : !!work && !workStoppable(work),
    decided: !!approval && (!!approval.decided || !!approval.state) }[kind.settled]
  // answered by another id that stands (a tap that failed before any outcome supersedes nothing: formOpen)
  const superseded = { 'answered by another id': !!by && by !== item.id && !formOpen(state, item.target),
    never: false }[kind.superseded]
  return { witnessed, settled, superseded }
}

// ------------------------------------------------------------------ what the person sees of an item

const look = (anchor, line, buttons = [], extra = {}) => ({ anchor, line, buttons, ...extra })
const failedLook = (anchor, line, item, extra = {}) => look(anchor, line, ['retry', 'remove'], { cause: item.reason, ...extra })
const held = (item) => item.status === 'waiting' || item.status === 'sent'

/** One item's look (P4A-SPEC 4 "What the person sees"): { anchor, line, buttons, askView, disabled, cause } or null
 *  (the stream draws the rest). Anchors: `outbox` (its own row at the end of the column), `row` (its request's row),
 *  `ask` (under the ask of its form), `work` (the work line), `approval` (the approval line). `cause`: why a failed
 *  item failed (`refused`, `unreachable`, `no_reply`). An ended Stop or decision marked `late` by the outbox (the
 *  stream has not shown its effect within OWNER_DEFAULTS.streamWaitMs) says so with a reload hint (B5-OUT2 L2).*/
export function lookOf(item, state) {
  if (!item) return null
  const shown = !!state?.requests?.[item.id]?.receivedSeq
  const words = !!state?.live?.[item.id]
  const witnessed = !!item.witnessed || factsOf(item, state).witnessed
  const removed = item.status === 'removed'
  if (item.kind === 'stop' && answerOfStop(item.target)) {
    // S18 - WORK-HANDOFF-S3-FIX: the Stop of an answer still being written: drawn disabled while on its way; once the
    // record holds the answer ("Stopped." in its words) nothing of it is drawn
    const req = state?.requests?.[answerOfStop(item.target)]
    if (!req || movedOn(req)) return null
    const sent = look('answer', null, ['stop'], { disabled: true })
    if (removed) return item.end === 'ended' ? sent : null
    return item.status === 'failed' ? look('answer', 'stopFailed', ['stop'], { cause: item.reason }) : sent
  }
  if (item.kind === 'stop') {
    // S18 - WORK-HANDOFF-S1-FIX (H1): a Stop on its way, or answered before the stream shows its flag, says no state
    // word of its own: its Stop is drawn disabled; "Stopping" comes only from the record (workState.js)
    const work = state?.work?.[item.target]
    if (!workStoppable(work)) return null
    const sent = look('work', null, ['stop'], { disabled: true })
    if (removed) {
      if (item.end === 'ended') return item.late ? look('work', 'stopUnseen') : sent
      // F3: the route says the work cannot move (409 not_now): a plain line, never a Stop the outbox would refuse
      return ['already', 'gone'].includes(item.end) ? look('work', 'stopNotNow') : null
    }
    return item.status === 'failed' ? look('work', 'stopFailed', ['stop'], { cause: item.reason }) : sent
  }
  if (item.kind === 'decide') {
    const approval = state?.approvals?.[item.target]
    if (!approval || approval.decided || approval.state) return null
    if (removed) {
      if (item.end === 'ended') {
        return item.late ? look('approval', 'decideUnseen') : look('approval', null, ['approve', 'reject'], { disabled: true })
      }
      if (item.end === 'already') return look('approval', OWNER_DEFAULTS.alreadyLine ? 'alreadyDecided' : 'decideGone')
      return item.end === 'gone' ? look('approval', 'decideGone') : null      // F1: 409 expired, 404 not_found
    }
    return item.status === 'failed' ? look('approval', 'decideFailed', ['approve', 'reject'], { cause: item.reason })
      : look('approval', null, ['approve', 'reject'], { disabled: true })
  }
  if (item.kind === 'tap') {
    const form = state?.requests?.[item.target]
    const open = formOpen(state, item.target)
    const ask = form?.answer ? 'ask' : 'outbox'       // the ask is not drawn (not in the stream yet): its own row
    if (removed) {
      if (item.end === 'already') return look(ask, 'alreadyAnswered', [], { askView: 'answered' })
      if (item.end === 'gone') return look(ask, 'tapGone', [], { askView: 'answered' })
      // F2: a 2xx writer null (the server has the tap, its request ended) says Sent until the stream answers the form
      if (item.end === 'ended' && open) return shown ? look('row', null, [], { askView: 'tapped' }) : look(ask, 'choiceSent', [], { askView: 'tapped' })
      return item.end === 'person' && shown ? look('row', null) : null
    }
    if (witnessed && shown) {
      const askView = open ? 'tapped' : 'answered'
      return item.status === 'failed' ? failedLook('row', 'noReply', item, { askView })
        : look('row', words ? null : 'waitingReply', [], { askView })
    }
    if (witnessed) {
      return item.status === 'failed' ? failedLook(ask, 'noReply', item, { askView: open ? 'confirm' : 'answered' })
        : look(ask, 'choiceSent', [], { askView: open ? 'tapped' : 'answered' })
    }
    if (item.status === 'waiting' && !item.confirmed) return look(ask, 'sending', OWNER_DEFAULTS.removeWhileSending ? ['remove'] : [], { askView: 'confirm' })
    if (held(item)) return look(ask, 'choiceSent', [], { askView: 'tapped' })      // a 2xx came: the server has it
    return failedLook(ask, item.confirmed ? 'noReply' : 'notSent', item, { askView: 'confirm' })
  }
  // a message or a retry
  // a 2xx writer null (`ended`): the request ended; the stream draws it, or it is older than the replay (B3 row 13b)
  if (removed) return item.end === 'person' && shown ? look('row', null) : null
  // B5-P3B-2: the ledger could not count it (503 usage_unavailable): nothing was stored or sent; its own plain line
  const unavailable = item.reason === 'usage_unavailable'
  if (witnessed && shown) {
    return item.status === 'failed' ? failedLook('row', unavailable ? 'usageUnavailable' : 'noReply', item)
      : look('row', words ? null : 'waitingReply')
  }
  if (held(item)) return look('outbox', 'sending', ['remove'])
  return failedLook('outbox', unavailable ? 'usageUnavailable' : item.confirmed || witnessed ? 'noReply' : 'notSent', item)
}

/** The tap item of a form: the live one, else the last that ended (its end may still draw a line). */
export function tapOf(formId, live = [], ended = []) {
  const mine = (i) => i.kind === 'tap' && i.target === formId
  return live.find(mine) || [...ended].reverse().find(mine) || null
}

/** The live retry item that names a failed request (one press, one retry). */
export const liveRetryOf = (rid, live = []) => live.find(i => i.kind === 'retry' && i.target === rid) || null

/** The id a tap of this form posts: the live tap item's, else a new one (no module map: a removed tap's id is gone). */
export const tapIdOf = (formId, live, fresh) => tapOf(formId, live, [])?.id || fresh()

// ------------------------------------------------------------------ the places that post (B5-OUT2)
//
// A control that posts (a choice, the stream's Retry, Stop, Approve, Reject) is drawn only from the look of its place:
// the look of the place's item, else the place's idle look (its controls offered again) when the stream offers the
// place and it has no item, or its item's look is none (an end the person or the stream decided). `out` is the
// outbox's view, { live, ended }. Every look of a place carries `of`, its item (or null), for `pressOf`.

const IDLE = Object.freeze({ ask: ['choices'], row: ['retryRequest'], work: ['stop'], answer: ['stop'], approval: ['approve', 'reject'] })
const idle = (anchor, of) => ({ anchor, line: null, buttons: [...IDLE[anchor]], idle: true, of })
const NONE = Object.freeze({ live: [], ended: [] })
const pick = (out, test) => (out || NONE).live.find(test) || [...(out || NONE).ended].reverse().find(test) || null
const placed = (l, of) => ({ ...l, of })

/** The ask of a form: its tap item's look at the ask (a line, Retry, Remove), "Sent" (text only) while the tap's own
 *  row holds it, nothing once the form is answered; else the choices, when `offered` (the stream: mine, open), with the
 *  line "That choice did not go through. Choose again." when a tap of it failed on the server.*/
export function askLook(formId, state, out, offered) {
  const of = pick(out, i => i.kind === 'tap' && i.target === formId)
  const own = lookOf(of, state)
  if (own?.anchor === 'ask') return placed(own, of)
  if (own?.askView === 'tapped') return { anchor: 'ask', line: 'choiceSent', buttons: [], of }
  if (own?.askView === 'answered') return { anchor: 'ask', line: null, buttons: [], of }
  if (!offered) return null
  const back = OWNER_DEFAULTS.failedTapLook === 'choices back' && tapFailedOf(state, formId)
  return { ...idle('ask', of), line: back ? 'tapFailed' : null }
}

/** The stream's failed line of a request (`offered`: it failed, it is mine and has words): on a tap's request no
 *  button and no line of its own (its choices came back under the ask with their line, B5-P3B-2; the fallback "Reply
 *  in a message." only with OWNER_DEFAULTS.failedTapLook 'reply in a message'); while a live retry item names it,
 *  nothing (that item draws itself, one press one retry); else Retry, a NEW request of origin retry. */
export function failedRowLook(req, out, offered) {
  if (!offered) return null
  if (req.origin === 'form') {
    return { anchor: 'row', line: OWNER_DEFAULTS.failedTapLook === 'choices back' ? null : 'formFailed', buttons: [], of: null }
  }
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

/** The approval line (`offered`: the approval is open): its decision item's look, else Approve and Reject. */
export function approvalLook(aid, state, out, offered = true) {
  if (!offered) return null
  const of = pick(out, i => i.kind === 'decide' && i.target === aid)
  const own = lookOf(of, state)
  return own ? placed(own, of) : idle('approval', of)
}


/** The look of a request's own item at its row (the live item of that id, else the ended one). */
export function rowLook(rid, state, out) {
  const of = pick(out, i => i.id === rid)
  const own = lookOf(of, state)
  return own?.anchor === 'row' ? placed(own, of) : null
}

/** The items drawn at their own outbox row (their request is not in the stream, or their ask is not drawn). */
export const outboxLooks = (state, out) => [...(out || NONE).live, ...(out || NONE).ended]
  .map(i => [i, lookOf(i, state)]).filter(([, l]) => l?.anchor === 'outbox').map(([i, l]) => placed(l, i))

/** What a press of `button` drawn by a place's look does: nothing when the look does not give it (or gives it
 *  disabled); the same id again for a failed Stop (the server sees one Stop); a new click id for a failed decision;
 *  else a new item (`again`: the place's earlier item ended, by the person or the stream, and its id may be used
 *  again: a Stop's id is its work's). */
export function pressOf(placeLook, button) {
  if (!placeLook || placeLook.disabled || !placeLook.buttons.includes(button)) return null
  const of = placeLook.of
  if (of && of.status === 'failed') return ['decide'].includes(of.kind) ? { replace: of.id } : { resend: of.id }
  if (of && held(of)) return null
  return { send: true, again: of?.status === 'removed' }
}
