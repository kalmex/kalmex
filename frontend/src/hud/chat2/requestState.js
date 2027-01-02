// Chat state comes from the stream; chats of earlier versions are read too. Durable sequence numbers are cursors, and shared chats can skip numbers.
import { refusalKey } from '../../shell/backend/refusal.js'
import { WORDS } from './outgoing.js'
import { stateOfItem } from './workState.js'

// In dev and test builds the stream state this module produces, and the rows
// of its row model, are READ-ONLY all the way down. Every write from outside the reducer throws, whatever its
// spelling (`x.f = v`, `x['f'] = v`, `Reflect.set`, `Object.assign`, `delete`, a write through another name), so no
// component, timer or alias can change a record the screen draws. A production build (import.meta.env.PROD) skips the
// wrapping, except the journeys' build (VITE_KALMEX_READ_ONLY_STATE=1),
// so a write throws in a real browser too. The reducer only ever builds new objects.
const READ_ONLY = !(import.meta && import.meta.env && import.meta.env.PROD) ||
  !!(import.meta && import.meta.env && import.meta.env.VITE_KALMEX_READ_ONLY_STATE === '1')
const VIEWS = new WeakMap()
const IS_VIEW = new WeakSet()
const REFUSE = () => {
  throw new TypeError('The stream state is read-only: only the reducer (hud/chat2/requestState.js) makes a new state')
}
const READ_ONLY_TRAPS = Object.freeze({
  get: (target, key, receiver) => readOnly(Reflect.get(target, key, receiver)),
  set: REFUSE, defineProperty: REFUSE, deleteProperty: REFUSE, setPrototypeOf: REFUSE, preventExtensions: REFUSE,
})
function readOnly(value) {
  if (!READ_ONLY || value === null || typeof value !== 'object' || IS_VIEW.has(value)) return value
  let view = VIEWS.get(value)
  if (!view) {
    view = new Proxy(value, READ_ONLY_TRAPS)
    VIEWS.set(value, view)
    IS_VIEW.add(view)
  }
  return view
}

const ended = ['answered', 'failed']
// Every value the receiver accepts for a field of the contract's closed lists, in ONE
// place, keyed by its path in the frame schema. The app cannot
// read that file (the self-hosted web image is built from frontend and the kit only), so exchange.test.mjs holds this
// object equal to the file: a kind the screen accepts and the contract does not name, or the other way round, fails
// there. The answer kinds the exchange window must draw are read from the file (answer_parts), never from here.
export const ENUMS = Object.freeze({
  'text.conversation.part': ['answer'],
  'drop.part': ['answer'],
  'request.received.origin': ['person', 'retry', 'schedule'],
  'request.outcome.outcome': ['answer', 'ask', 'cannot'],
  'request.outcome.basis': ['chat'],
  'request.outcome.routing.reason': ['conversation_fixed', 'fallback'],
  'request.outcome.routing.chosen': ['chosen_by_person', 'chosen_by_business'],
  'action.opened.state': ['waiting'],
  'action.changed.state': ['waiting', 'done', 'rejected', 'failed', 'unsure'],
  'answer.committed.kind': ['answer', 'ask', 'cannot'],
  'answer.committed.written_by': ['conversation'],
  'answer.committed.form.fields[].kind': ['text', 'person', 'date', 'time', 'amount', 'choice'],
  'answer.committed.outputs[].kind': ['document', 'spreadsheet', 'image', 'video', 'draft'],
  'answer.committed.cost_basis': ['measured', 'estimated'],
  'request.state.state': ['received', 'answered', 'failed'],
  'output.added.kind': ['document', 'spreadsheet', 'image', 'video', 'draft'],
  'request.charged.why': ['open'],
  'request.charged.basis': ['measured', 'estimated'],
})
export const MAX_TEXT = 200000

// Receiver shapes mirror frames.schema.json.
const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value)
const isString = value => typeof value === 'string'
const isBoolean = value => typeof value === 'boolean'
const nonempty = value => isString(value) && value.length > 0
/** Characters as the database counts them (char_length: code points), never UTF-16 units. */
export function chars(text) {
  let n = 0
  for (const _ of text) n += 1
  return n
}
const any = () => true
const exact = expected => value => value === expected
const oneOf = values => value => values.includes(value)
const of = path => oneOf(ENUMS[path])
const string = (min, max) => value => {
  if (!isString(value)) return false
  const n = chars(value)
  return n >= min && n <= max
}
const integer = (min, max = Infinity) => value => Number.isInteger(value) && value >= min && value <= max
const number = min => value => Number.isFinite(value) && value >= min
const nullable = check => value => value === null || check(value)
const arrayOf = check => value => Array.isArray(value) && value.every(check)
function shape(required, optional = {}, closed = false) {
  const requiredFields = Object.entries(required)
  const optionalFields = Object.entries(optional)
  return value => isObject(value) &&
    requiredFields.every(([key, check]) => Object.hasOwn(value, key) && check(value[key])) &&
    optionalFields.every(([key, check]) => !Object.hasOwn(value, key) || check(value[key])) &&
    (!closed || Object.keys(value).every(key => Object.hasOwn(required, key) || Object.hasOwn(optional, key)))
}

const routing = shape({}, { conversation: nullable(string(0, 120)),
  reason: of('request.outcome.routing.reason'),
  fallback_from: nullable(string(0, 120)), retries: integer(0, 2), first_word_ms: nullable(integer(0)),
  first_token_retried: isBoolean,
  chosen: nullable(of('request.outcome.routing.chosen')), tainted: isBoolean })
const cardEvent = state => shape({
  action_id: nonempty, tool: nonempty, title: nonempty,
  fields: arrayOf(shape({ key: nonempty, label: nonempty, value: any }, { choices: nullable(arrayOf(nonempty)) })),
  outside: arrayOf(isString), state: of(state),
  result: nullable(shape({}, { text: nullable(isString), link: nullable(isString) })),
}, { place: integer(0) })
const currentForm = shape({ title: isString, fields: arrayOf(shape({
  key: nonempty, label: nonempty, options: arrayOf(nonempty), free: isBoolean,
})) })
const formField = shape({ key: string(1, 64), kind: of('answer.committed.form.fields[].kind') },
  { label: string(0, 200), required: isBoolean, options: arrayOf(string(1, 200)) })
const form = shape({ form_id: string(1, 64), fields: arrayOf(formField) },
  { title: string(0, 200) })

// an output of an answer: its kind from the contract's closed list (the database's own check)
const output = value => isObject(value) && (!Object.hasOwn(value, 'kind') || of('answer.committed.outputs[].kind')(value.kind))

const serverFrames = {
  ready: shape({ type: exact('ready'), after: integer(0) }, {}, true),
  again: shape({ type: exact('again'), after: integer(0) }, {}, true),
  keepalive: shape({ type: exact('keepalive') }, {}, true),
  doing: shape({ type: exact('doing'), request_id: string(1, 64), tools: arrayOf(string(1, 80)) }, { open: string(1, 4096),
    picture: shape({ width: integer(1), height: integer(1) }, { id: string(1, 64), about: string(0, 1000) }) }, true),
  step: shape({ type: exact('step'), request_id: string(1, 64), step: shape({ n: integer(1), kind: string(1, 20), state: string(1, 20) }) }, {}, true),
  'text.conversation': shape({ type: exact('text'), request_id: string(1, 64), part: of('text.conversation.part'), at: integer(0),
    text: string(1, MAX_TEXT) }, { by: exact('conversation'), attempt: integer(1, 3), generation: integer(1) }, true),
  drop: shape({ type: exact('drop'), request_id: string(1, 64), part: of('drop.part'), attempt: integer(1, 3),
    generation: integer(1), drop: exact(true) }, {}, true),
}
const chargedOpen = shape({ recorded: exact(false), why: of('request.charged.why'), open: integer(1) })
const chargedRecorded = shape({ recorded: exact(true), total_usd: number(0), basis: of('request.charged.basis'),
  open: integer(0), charges: integer(1), parts: Array.isArray,
  models: arrayOf(shape({ part: isString, provider: isString, model: isString },
    { cost_usd: number(0), open: integer(1) })) }, { cost_usd: number(0) })
const durableEnvelope = shape({ seq: integer(1), type: isString, request_id: nullable(string(1, 64)), at: string(1, 64), data: isObject }, {}, true)
const durableData = {
  'request.received': shape({ message: nullable(isString), origin: of('request.received.origin'),
    origin_ref: nullable(isString), request_seq: integer(1) }, { author_id: nullable(isString) }),
  'request.outcome': shape({ outcome: of('request.outcome.outcome'),
    basis: nullable(of('request.outcome.basis')),
    routing: routing }),
  'action.opened': cardEvent('action.opened.state'),
  'action.changed': cardEvent('action.changed.state'),
  'answer.committed': shape({ kind: of('answer.committed.kind'),
    text: nullable(isString), written_by: of('answer.committed.written_by'),
    form: nullable(value => form(value) || currentForm(value)),
    cannot: nullable(isObject), notes: nullable(Array.isArray),
    links: nullable(Array.isArray), outputs: nullable(arrayOf(output)), reply_to_seq: integer(1) }, { text_chars: integer(0), option: nullable(isString), cost_usd: nullable(number(0)),
    cost_basis: nullable(of('answer.committed.cost_basis')) }),
  'request.state': shape({ state: of('request.state.state'),
    failure: nullable(shape({}, { plain_key: string(1, 64) })) }),
  'receipt.recorded': shape({ receipt_id: nonempty }),
  'output.added': shape({ output_id: nonempty }, { kind: of('output.added.kind') }),
  'form.answered': shape({ form_request_id: nonempty, by_request_id: nonempty }),
  // The price mark of a reply, written by its writer: the registry's costs.charges answer as it is: the figures of the settled charges
  // (the reply's own cost only when settled), or recorded false while every charge is open: never a 0
  'request.charged': value => chargedOpen(value) || chargedRecorded(value),
  'memory.hidden': shape({ code: exact('forgotten') }, {}, true),
}

export const FRAME_KINDS = Object.freeze([...Object.keys(serverFrames), ...Object.keys(durableData)])

function isServerFrame(frame) {
  if (!isObject(frame)) return false
  const kind = frame.type === 'text' ? 'text.conversation' : frame.type
  return Object.hasOwn(serverFrames, kind) && serverFrames[kind](frame)
}

function isDurableFrame(frame) {
  return durableEnvelope(frame) && Object.hasOwn(durableData, frame.type) &&
    (frame.type !== 'memory.hidden' || frame.request_id === null) && durableData[frame.type](frame.data)
}

/** A durable event that says a fact was forgotten (a valid memory.hidden: no request, code forgotten). */
export function isForgetEvent(frame) {
  return isDurable(frame) && frame.type === 'memory.hidden' && isDurableFrame(frame)
}

export function initialState() {
  return readOnly({ cursor: 0, ignored: 0, drops: {}, requests: {}, order: [], receipts: {}, outputs: {}, live: {}, doing: {}, drawing: {}, opening: {}, steps: {} })
}

const isDurable = (e) => Number.isInteger(e?.seq)

function withRequest(state, id, patch) {
  const old = Object.hasOwn(state.requests, id) ? state.requests[id] : { id }
  return { ...state.requests, [id]: { ...old, ...patch } }
}

/** One durable event into the state. Returns the same object when the event is not newer than the cursor. */
export function applyEvent(state, event) {
  return readOnly(nextOf(state, event))
}

function nextOf(state, event) {
  if (!isDurable(event) || (event.seq > 0 && event.seq <= state.cursor)) return state
  if (!isDurableFrame(event)) return { ...state, cursor: Math.max(state.cursor, event.seq), ignored: state.ignored + 1 }
  const d = event.data
  const rid = event.request_id || null
  const req = Object.hasOwn(state.requests, rid) ? state.requests[rid] : {}
  const s = { ...state, cursor: event.seq }
  const clearLive = () => {
    if (!Object.hasOwn(state.live, rid)) return
    s.live = { ...state.live }
    delete s.live[rid]
  }
  switch (event.type) {
    case 'request.received':
      if (rid === null) break
      s.requests = withRequest(state, rid, { seq: d.request_seq, authorId: d.author_id, message: d.message, origin: d.origin || 'person',
        originRef: d.origin_ref || null, receivedSeq: event.seq, state: req.state || 'received' })
      if (!state.order.includes(rid)) s.order = [...state.order, rid]
      break
    case 'request.outcome':
      s.requests = withRequest(state, rid, { outcome: d.outcome, basis: d.basis, routing: d.routing || {} })
      if (d.outcome !== 'answer') clearLive()
      break
    case 'action.opened':
    case 'action.changed': {
      if (!rid) break
      const actions = [...(req.actions || [])]
      const index = actions.findIndex(a => a.action_id === d.action_id)
      if (index < 0) actions.push(d)
      else actions[index] = d
      // in the order they were asked for, not in the order they were written; one without a place comes after
      const place = a => (Number.isInteger(a.place) ? a.place : Number.MAX_SAFE_INTEGER)
      actions.sort((a, b) => place(a) - place(b))
      s.requests = withRequest(state, rid, { actions })
      break
    }
    case 'answer.committed': {
      if (req.answer || ended.includes(req.state)) break
      s.requests = withRequest(state, rid, { answer: { kind: d.kind, text: d.text, form: d.form, notes: d.notes || [],
        links: d.links || [], outputs: d.outputs || [], option: d.option,
        replyToSeq: d.reply_to_seq }, answerSeq: event.seq })
      clearLive()
      break
    }
    case 'request.state':
      if (d.state === 'received' || ended.includes(req.state)) break
      s.requests = withRequest(state, rid, { state: d.state, failure: d.failure })
      clearLive()
      break
    case 'receipt.recorded':
      s.receipts = { ...state.receipts, [d.receipt_id]: { ...d, requestId: rid, eventSeq: event.seq } }
      break
    case 'output.added':
      s.outputs = { ...state.outputs, [d.output_id]: { ...d, requestId: rid } }
      break
    case 'form.answered':
      s.requests = withRequest(state, d.form_request_id, { formAnsweredBy: d.by_request_id })
      break
    case 'request.charged':
      // the newest stands: a charge settled late writes a second one
      if (rid === null) break
      s.requests = withRequest(state, rid, { charge: chargeFrom(d, { seq: event.seq }) })
      break
    default:
      return { ...state, cursor: event.seq }
  }
  return s
}

const liveKey = (frame) => [frame.generation ?? 0, frame.attempt ?? 0]
const compareKey = (a, b) => a[0] - b[0] || a[1] - b[1]

const canStream = (req) => !req?.answer && !req?.outcome && !ended.includes(req?.state)

function applyDrop(state, frame) {
  const rid = frame.request_id
  const live = state.live[rid]
  const key = liveKey(frame)
  if (!canStream(state.requests[rid]) ||
      (live?.key && compareKey(key, live.key) < 0) ||
      (Object.hasOwn(state.drops, rid) && compareKey(key, state.drops[rid]) <= 0)) return state
  const next = { ...state, drops: { ...state.drops, [rid]: key } }
  if (live?.key) {
    next.live = { ...state.live }
    delete next.live[rid]
  }
  return next
}

/** Append only the unseen suffix of a replay. A newer writer or attempt starts a fresh part. */
export function applyText(state, frame) {
  const got = textOf(state, frame)
  return { state: readOnly(got.state), gap: got.gap }
}

function textOf(state, frame) {
  const rid = frame.request_id
  const req = state.requests[rid]
  const live = state.live[rid]
  const key = liveKey(frame)
  const order = live?.key ? compareKey(key, live.key) : 0
  if (!canStream(req) || order < 0 || (Object.hasOwn(state.drops, rid) && compareKey(key, state.drops[rid]) <= 0)) return { state, gap: false }
  const have = order === 0 && live ? live.text : ''
  const length = Array.from(have).length
  if (frame.at > length) return { state, gap: true }
  const text = have + Array.from(frame.text).slice(length - frame.at).join('')
  if (text === have) return { state, gap: false }
  return { state: { ...state, live: { ...state.live, [rid]: { text, key } } }, gap: false }
}

/** A text frame in the contract but for its length: more than MAX_TEXT characters. */
function isOverlong(frame) {
  return isObject(frame) && frame.type === 'text' && isString(frame.text) && frame.text.length > MAX_TEXT &&
    isServerFrame({ ...frame, text: 'x' }) && chars(frame.text) > MAX_TEXT
}

export function reduce(state, frame) {
  const got = reduceOf(state, frame)
  return { state: readOnly(got.state), gap: got.gap }
}

function reduceOf(state, frame) {
  if (isDurable(frame)) return { state: applyEvent(state, frame), gap: false }
  if (!isServerFrame(frame)) {
    const counted = { ...state, ignored: state.ignored + 1 }
    // An over-long text frame is counted and closes those words: they go, and the later words of the same key are ignored
    // without a gap until the committed answer, which has no length limit. Without this, every reconnect would replay the
    // whole text at 0 and be refused again: a loop.
    return { state: isOverlong(frame) ? applyDrop(counted, frame) : counted, gap: false }
  }
  if (frame.type === 'text') return applyText(state, frame)
  // the tools that run now for a request that has no words yet: said by the server, never stored
  if (frame.type === 'doing') return { state: { ...state, doing: { ...state.doing, [frame.request_id]: frame.tools },
    drawing: { ...state.drawing, [frame.request_id]: frame.picture || null },
    ...(frame.open ? { opening: { ...state.opening, [frame.request_id]: frame.open } } : {}) }, gap: false }
  // a step of the answer as it stands now (hud/flow): for its author only, kept until the chat is read again
  if (frame.type === 'step') return { state: { ...state, steps: { ...state.steps, [frame.request_id]: { ...state.steps[frame.request_id], [frame.step.n]: frame.step } } }, gap: false }
  if (frame.type === 'drop') return { state: applyDrop(state, frame), gap: false }
  return { state, gap: false }
}

export function isMine(request, me) {
  return !!me && request?.authorId === me
}

/** A model question belongs to its author. Their next message ends the round. */
export function questionOf(state, rid, { me } = {}) {
  const request = state?.requests?.[rid]
  const { kind, form } = request?.answer ?? {}
  if (!['ask', 'answer'].includes(kind) || !Array.isArray(form?.fields)) return null
  const fields = form.fields.filter(f => typeof f?.label === 'string' && f.label.trim())
    .map(f => ({ key: String(f.key || ''), label: f.label, free: f.free, kind: String(f.kind || 'text'),
      options: Array.isArray(f.options) ? f.options.filter(o => typeof o === 'string' && o) : [] }))
  // A side answer records the original form id. Pause controls during an outstanding send.
  const latest = Object.values(state.requests).reduce((last, r) =>
    r && isMine(r, me) && r.seq > last.seq ? r : last, request)
  const answered = !formOpen(state, rid)
  return { fields, title: form.title, answered, canPick: isMine(request, me) && latest === request && !answered, round: latest.seq }
}

/** The dot's reason. */
export function whyOf(request) {
  const reason = request?.routing?.reason
  return request?.answer && ENUMS['request.outcome.routing.reason'].includes(reason) ? reason : null
}

/** The request failed: the one place that reads it for the screens outside the row model. */
export const isFailed = (req) => req?.state === 'failed'

/** The request ended with what it was asked for: the orb's "finished" (the row model reads a recorded state; no screen does).*/
export const requestCompleted = (request) => request?.state === 'answered'

/** The ONE rule of "this form is open": no request answers it, or the request that answered it failed before any outcome
 *  (it did nothing). */
export function formOpen(state, formId) {
  const by = state?.requests?.[formId]?.formAnsweredBy
  const answering = state?.requests?.[by]
  return !by || (isFailed(answering) && !answering.outcome)
}

/** The text key of a failed request's own line when it has its own (a request the ledger could not count,
 *  failure code usage_unavailable, says the plain line of 503 usage_unavailable), else null: the column then says the failure's plain key
 *  (`hud.chat2.failure.<plain_key>`). */
export function failureKeyOf(req) {
  if (req?.failure?.code === 'usage_unavailable') return WORDS.usageUnavailable
  return req?.failure?.code === 'model_not_allowed' ? refusalKey(req.failure.code) : null
}

const OPENS_ISOLATE = new Set([0x2066, 0x2067, 0x2068])
/** The closers a title needs so that it ends where its slot ends: one U+2069 for every isolate the
 *  title opens and does not close. A browser draws an isolating element by bracketing it with isolate controls in the
 *  paragraph's text, so a title's own unclosed isolate would take the element's closer and keep the words after the
 *  slot inside it. With these closers every isolate the title opened ends inside the slot, and so does every embedding
 *  or override opened after it; what is left open at the title's own level ends at the slot's edge. Nothing of the
 *  title is removed or changed. */
export function titleClosers(title) {
  let open = 0
  for (const ch of String(title || '')) {
    const c = ch.codePointAt(0)
    if (OPENS_ISOLATE.has(c)) open += 1
    else if (c === 0x2069 && open > 0) open -= 1
  }
  return '\u2069'.repeat(open)
}

/** One answer of the registry's costs.charges `one` (services/registry/reads.py charge: `request.charged`, or the same
 *  read through GET /brain/v2/requests/{rid}/charge) as the request's charge: the SETTLED LEDGER TOTAL of the whole
 *  request (`total_usd`, services/usage/ledger.py request_cost), its models, and how many charges are still open. An
 *  answer that is not one of the contract's two shapes is nothing recorded (no mark, never $0). */
function chargeFrom(d, extra) {
  if (chargedOpen(d)) return { recorded: false, usd: null, about: false, open: d.open, models: [], ...extra }
  if (chargedRecorded(d)) return { recorded: true, usd: d.total_usd, about: d.basis === 'estimated', open: d.open, models: d.models.map(m => m.model), ...extra }
  return { none: true, models: [], ...extra }
}

/** The request's charge as the one read answered it when fetched: it stands over the mark the stream wrote.*/
export function withCharge(state, rid, body) {
  if (!Object.hasOwn(state.requests, rid)) return state
  return readOnly({ ...state, requests: withRequest(state, rid, { charge: chargeFrom(body, { fetched: true }) }) })
}

/** A mark the stream wrote before every charge was settled, or with an estimate, is read once more: the receipt may be
 *  there by now. */
export function needsCharge(request) {
  const c = request?.charge
  return !!request?.answer && !c?.fetched && !!(c?.about || c?.open)
}

/** THE cost shown about a request (the reply dot's price mark and its popover): the
 *  settled ledger total of the whole request, with its models in call order without repeats. `open` (not settled yet)
 *  while any charge is open: never a partial figure. Null when nothing is recorded: never a cost of zero. */
export function costOf(request) {
  const c = request?.charge
  if (!c || c.none || !request.answer) return null
  const open = c.recorded === false || c.open > 0 || c.usd === null
  return { usd: open ? null : c.usd, about: c.about, open, models: [...new Set(c.models)] }
}

/** The reasons a skipped pick has its own plain words for (`models.dropped.<reason>`); any other is `other`. */
export const DROPPED_REASONS = ['not_allowed', 'no_key', 'not_answering', 'retired', 'cannot_do', 'not_listed',
  'unpriced', 'no_credit', 'rejected']

/** The choices a reply could not use: from the recorded routing only
 *  (`routing.dropped`, written by the conversation), each a pick of the person or the business that was skipped when
 *  the request ran, with the plain reason and the model that answered instead (the routing's own `conversation`,
 *  without its effort). Kalmex's own recommendation skipped is not a choice of anyone's: not said. Each item: whether
 *  it was the business's choice, the chosen model, the model that answered and `why`: the reason that has its own line
 *  (`models.dropped.<reason>`, else `other`); empty when nothing was skipped or the reply has not come yet. */
export function droppedOf(request) {
  const routing = request?.routing
  if (!request?.answer || !Array.isArray(routing?.dropped)) return []
  const answered = typeof routing.conversation === 'string' ? routing.conversation.split('@')[0] : null
  if (!answered) return []
  // a model skipped because it paused is said once, by the handover line (handoverOf), never twice
  const lines = routing.dropped.filter(d => d && typeof d.model === 'string' &&
    ['chat', 'person', 'business'].includes(d.layer) && d.reason !== 'paused')
    .map(d => ({ business: d.layer === 'business', model: d.model, answered,
      why: DROPPED_REASONS.includes(d.reason) ? d.reason : 'other' }))
  // A successful recommendation only retains pause skips. Other recommendation skips on a successful
  // reply mean an allowance alternative was selected.
  if (!lines.length && !handoverOf(request) && routing.dropped.some(d => d?.layer === 'kalmex' && d.reason !== 'paused')) {
    lines.push({ recommendation: true, answered })
  }
  return lines
}

/** The model that was not answering, and the model that answered instead:
 *  from the recorded routing only, `reason` fallback with `fallback_from` (the model that paused in this request, or
 *  that the minute's skip mark passed over) and `conversation` (the model that answered), each without its effort.
 *  Null when the reply was not handed over or has not come yet. */
export function handoverOf(request) {
  const routing = request?.routing
  if (!request?.answer || routing?.reason !== 'fallback') return null
  const from = typeof routing.fallback_from === 'string' ? routing.fallback_from.split('@')[0] : null
  const answered = typeof routing.conversation === 'string' ? routing.conversation.split('@')[0] : null
  return from && answered && from !== answered ? { from, answered } : null
}

/** What an answer says about its model: the choices it could not use, or that another model took over. A refused account is
 *  said by its reason alone. */
function modelNoteOf(request) {
  const lines = droppedOf(request), handed = handoverOf(request)
  return { lines, handed: handed && lines.some(x => x.model === handed.from) ? null : handed }
}

const newestAnswer = (state, authorId, before = Infinity) => Object.values(state?.requests || {})
  .filter(r => r.authorId === authorId && r.seq < before && r.answer && r.routing?.conversation)
  .reduce((last, r) => (!last || r.seq > last.seq ? r : last), null)

/** The same, said only where it is new: nothing when this person's answer before said it already. */
export function newModelNote(state, request) {
  const note = modelNoteOf(request)
  const last = newestAnswer(state, request.authorId, request.seq)
  return last && JSON.stringify(modelNoteOf(last)) === JSON.stringify(note) ? { lines: [], handed: null } : note
}

/** The person's newest answer when another model than the chosen one gave it, else ''. */
export function lastModelNote(state, me) {
  const last = newestAnswer(state, me)
  const { lines, handed } = modelNoteOf(last)
  return lines.length || handed ? last.id : ''
}

/** How the Checking line of request `rid` ends, read from the records by the row model (no screen module
 *  reads a recorded state): 'failed', 'words' (something of it is on the screen), 'ended' (an answer without words), else null. */
export function checkingEndOf(state, rid) {
  const req = state.requests[rid]
  if (!req) return null
  if (isFailed(req)) return 'failed'
  const words = [req.answer?.text, state.live[rid]?.text].some(value => value?.trim()) || !!state.drawing?.[rid]
  if (words) return 'words'
  return requestCompleted(req) || req.answer ? 'ended' : null
}

/** An action whose yes started a background job. */
export const startedJob = (action) => action?.tool === 'start_job' && action.state === 'done'

/** A background job as its card or its steps carry it ({ state }), by the one table of a job's state (workState.js): the
 *  card's `waiting` is what the list of work calls waiting for approval (backend services/mind/jobs.py on_screen). */
export function jobLife(job) {
  const work = job && { state: job.state === 'waiting' ? 'waiting_approval' : job.state }
  return stateOfItem(work)
}

/** A person's received answer can be stopped while waiting or streaming, before any outcome. */
export function canStopAnswer(state, rid, { me } = {}) {
  const request = state.requests[rid]
  if (!isMine(request, me) || request.answer || request.outcome || (request.state || 'received') !== 'received') return false
  return request.origin === 'person' || request.origin === 'retry' || !!state.live?.[rid]
}

/** The request's view, the only place a view is decided. `items`: the outbox's live items. */
export function viewOf(state, rid, { items } = {}) {
  const request = state.requests[rid]
  const own = (items || []).find(i => i.id === rid)
  if (!request?.receivedSeq) return own?.status === 'failed' ? 'failed' : 'sending'
  if (request.answer) return 'answered'
  if (isFailed(request)) return 'failed'
  if (requestCompleted(request)) return 'answered'
  if (request.outcome) return 'decided'
  return state.live[rid] ? 'words' : 'waiting'
}

/** The chat column's rows, in order: each request at its seq with its message,
 *  the words being written, and its answer under it, always. An
 *  answer that came after newer requests also gets a notice at the bottom that jumps to it (`late`), until the person
 *  sends something after it. An answer is drawn once, under its own question; never between a newer question and its
 *  answer. */
export function columnRows(state) {
  const requests = state.order.map(id => state.requests[id]).filter(Boolean).sort((a, b) => (a.seq || 0) - (b.seq || 0))
  const rows = []
  const late = []
  requests.forEach((req, i) => {
    const answeredLate = !!req.answer && requests.slice(i + 1).some(r => (r.receivedSeq || 0) < (req.answerSeq || 0))
    rows.push({ key: req.id, request: req, live: state.live[req.id] || null, answerHere: !!req.answer })
    const seenSince = requests.some(r => (r.receivedSeq || 0) > (req.answerSeq || 0))
    if (answeredLate && !seenSince) late.push({ key: `${req.id}:late`, request: req, late: true, at: req.answerSeq })
  })
  late.sort((a, b) => a.at - b.at)
  return readOnly(rows.concat(late))
}

// Older receipt events carry the stored status beside the provider's actual outcome.
export function actionCodeOf(said) {
  const status = said.state || said.status
  const outcome = said.action_outcome || said.outcome
  const reason = said.reason_code || said.error_code || said.code
  if (status === 'unknown' || outcome === 'unknown') {
    return ['action_timeout', 'not_confirmed', 'uncertain'].includes(reason) ? reason : 'unknown'
  }
  if (['rejected', 'expired', 'stopped'].includes(status)) return status
  if (outcome === 'waiting' && ['running', 'done', 'failed'].includes(status)) return 'waiting_provider'
  if (status === 'done' && outcome === 'failed') return reason || 'failed'
  if (status === 'done' && !['sent', 'done'].includes(outcome)) return 'unknown'
  if (status === 'pending') return 'waiting_approval'
  return reason || status || outcome
}

/** The receipts of a request that no card of it shows: one for each action, its latest recorded outcome. */
export function receiptsOf(state, requestId) {
  const latest = new Map()
  for (const receipt of Object.values(state.receipts).filter(r => r.requestId === requestId)) {
    const id = receipt.allowed_by?.approval_id
    const key = id ? 'approval:' + id : 'receipt:' + receipt.receipt_id
    const previous = latest.get(key)
    const closed = item => !['waiting_approval', 'running', 'paused', 'asked'].includes(item.told?.state || item.status)
    if (!previous || (closed(receipt) !== closed(previous) ? closed(receipt) : receipt.eventSeq > previous.eventSeq)) {
      latest.set(key, receipt)
    }
  }
  // an action's own card shows its end: its line in the Action log is not said a second time
  const cards = new Set((state.requests[requestId]?.actions || []).map(a => a.action_id))
  return [...latest.values()].filter(r => !cards.has(r.allowed_by?.approval_id))
}
