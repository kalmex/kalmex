// Chat state comes from the stream. The receiver accepts legacy writer fields only where the B5 contract
// permits them. Durable sequence numbers are cursors, and shared chats can skip numbers.
import { refusalKey } from '../../shell/backend/refusal.js'
import { WORDS, lookOf, tapOf } from './outgoing.js'
import { stateOf, stateOfItem } from './workState.js'

// S18 - WORK-HANDOFF-S1-FIX3 (the orchestrator's ruling after CHECK-S1-FIX2.md H-B2; engineering rule 16: the
// mechanism changes, not the text search): in dev and test builds the stream state this module produces, and the rows
// of its row model, are READ-ONLY all the way down. Every write from outside the reducer throws, whatever its
// spelling (`x.f = v`, `x['f'] = v`, `Reflect.set`, `Object.assign`, `delete`, a write through another name), so no
// component, timer or alias can change a record the screen draws. A production build (import.meta.env.PROD) skips the
// wrapping, except the journeys' build (VITE_KALMEX_READ_ONLY_STATE=1, tools/journeys/run.py: S18 -
// WORK-HANDOFF-S1-FIX4), so a write throws in a real browser too. The reducer only ever builds new objects.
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

export const PARTS = ['ack', 'answer']   // (ENUMS 'text.conversation.part' and 'drop.part')

export const SCREEN_VIEWS = Object.freeze([
  'sending', 'waiting', 'words', 'decided', 'working', 'confirm', 'tapped', 'answered', 'failed',
])

const ended = ['answered', 'done', 'stopped', 'failed']
// S28 - CHAT-EXCHANGE-WINDOW fix 2: every value the receiver accepts for a field of the contract's closed lists, in ONE
// place, keyed by its path in docs/evidence/b5/frames.schema.json (`enum` and `receiver_enum` together). The app cannot
// read that file (the self-hosted web image is built from frontend and the kit only), so exchange.test.mjs holds this
// object equal to the file: a kind the screen accepts and the contract does not name, or the other way round, fails
// there. The answer kinds the exchange window must draw are read from the file (answer_parts), never from here.
export const ENUMS = Object.freeze({
  'text.conversation.part': ['ack', 'answer'],
  'text.work.part': ['answer'],
  'drop.part': ['ack', 'answer'],
  'request.received.origin': ['person', 'form', 'retry', 'schedule'],
  'request.outcome.outcome': ['answer', 'ask', 'cannot', 'control', 'delegate'],
  'request.outcome.basis': ['social', 'chat', 'board', 'abilities', 'knowledge'],
  // too_long: a reply longer than the chat holds, handed to background work; old_runtime: the
  // reason the live B3 legacy writer stores (frames.schema.json receiver_enum): accepted, never explained by a dot
  'request.outcome.routing.reason': ['conversation_fixed', 'stepped_up_rule', 'stepped_up_unsure', 'fallback', 'form', 'too_long', 'old_runtime'],
  'request.outcome.routing.chosen': ['chosen_by_person', 'chosen_by_business'],
  'action.opened.state': ['waiting'],
  'action.changed.state': ['waiting', 'done', 'rejected', 'failed', 'unsure'],
  'answer.committed.kind': ['answer', 'ask', 'cannot', 'control', 'result', 'stopped', 'failed'],
  'answer.committed.written_by': ['conversation', 'work'],
  'answer.committed.form.purpose': ['confirm', 'pick_target', 'work_limit'],
  'answer.committed.form.action': ['stop', 'steer'],
  'answer.committed.form.fields[].kind': ['text', 'person', 'date', 'time', 'amount', 'choice'],
  'answer.committed.outputs[].kind': ['document', 'spreadsheet', 'image', 'video', 'draft'],
  'answer.committed.cost_basis': ['measured', 'estimated'],
  'request.state.state': ['received', 'answered', 'working', 'done', 'stopped', 'failed'],
  'work.created.kind': ['think', 'quick', 'long'],
  'work.created.executor': ['inline', 'worker'],
  'work.state.state': ['queued', 'planning', 'running', 'waiting_approval', 'waiting_info', 'paused', 'done', 'stopped', 'failed'],
  'work.state.spent_basis': ['measured', 'estimated'],
  'output.added.kind': ['document', 'spreadsheet', 'image', 'video', 'draft'],
  'plan.proposed.kind': ['plan', 'continue'],
  'plan.decided.kind': ['plan', 'continue'],
  'request.charged.why': ['open'],
  'request.charged.basis': ['measured', 'estimated'],
})
const purposes = ENUMS['answer.committed.form.purpose']
// the routing reasons a dot explains (the sender's list: the legacy writer's receiver-only reason is never explained)
const receivedOnly = ['old_runtime']
const reasons = ENUMS['request.outcome.routing.reason'].filter(r => !receivedOnly.includes(r))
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
// B5-P3B-2 fix round 1 (H1): what each choice's item is, one per option (null: no item, Not now), drawn as plain text
// beside its button, never inside it
const itemNote = nullable(shape({ outside: isBoolean }, { title: nullable(string(0, 200)), number: nullable(integer(1)),
  asked: nullable(string(0, 64)) }))
const form = shape({ form_id: string(1, 64), fields: arrayOf(formField) },
  { title: string(0, 200), for_tool: nullable(isString), work_item_id: nullable(isString),
    purpose: nullable(of('answer.committed.form.purpose')), action: nullable(of('answer.committed.form.action')), item_notes: arrayOf(itemNote) })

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
  'text.work': shape({ type: exact('text'), request_id: string(1, 64), part: of('text.work.part'), by: exact('work'),
    at: integer(0), text: string(1, MAX_TEXT) }, {}, true),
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
  'ack.committed': shape({ text: string(1, 4000), reply_to_seq: integer(1) }),
  'action.opened': cardEvent('action.opened.state'),
  'action.changed': cardEvent('action.changed.state'),
  'answer.committed': shape({ kind: of('answer.committed.kind'),
    text: nullable(isString), written_by: of('answer.committed.written_by'), work_item_id: nullable(isString),
    form: nullable(value => form(value) || currentForm(value)),
    control: nullable(isObject), cannot: nullable(isObject), notes: nullable(Array.isArray),
    links: nullable(Array.isArray), outputs: nullable(arrayOf(output)), reply_to_seq: integer(1) }, { text_chars: integer(0), option: nullable(isString), cost_usd: nullable(number(0)),
    cost_basis: nullable(of('answer.committed.cost_basis')) }),
  'request.state': shape({ state: of('request.state.state'),
    failure: nullable(shape({}, { plain_key: string(1, 64) })) }),
  'work.created': shape({ work_item_id: nonempty, kind: of('work.created.kind'), title: string(1, 80),
    executor: of('work.created.executor'), budget_usd: nullable(number(0)) }),
  'work.planned': shape({ work_item_id: nonempty, steps: Array.isArray }),
  'work.step': shape({ work_item_id: nonempty, step: isObject }),
  'work.state': shape({ work_item_id: nonempty,
    state: of('work.state.state'),
    stopping: isBoolean, reason_code: nullable(isString), spent_usd: nullable(number(0)),
    budget_usd: nullable(number(0)), executor: nullable(isString) }, { waiting_on: any, spent_basis: nullable(of('work.state.spent_basis')) }),
  'approval.opened': shape({ approval_id: nonempty }),
  'approval.decided': shape({ approval_id: nonempty }),
  'receipt.recorded': shape({ receipt_id: nonempty }),
  'output.added': shape({ output_id: nonempty }, { kind: of('output.added.kind') }),
  'form.answered': shape({ form_request_id: nonempty, by_request_id: nonempty }),
  notice: shape({ code: string(1, 64) }),
  'plan.proposed': shape({ plan_id: nonempty, work_item_id: nonempty, version: integer(1), state: nonempty }, { kind: of('plan.proposed.kind') }),
  'plan.decided': shape({ plan_id: nonempty, work_item_id: nonempty, version: integer(1), state: nonempty }, { kind: of('plan.decided.kind') }),
  // S18 - REGISTRY-SLICE-1: the slip record of a lookup, and the price mark of a reply (both written by its writer)
  'lookup.done': shape({ item: string(1, 64), op: string(0, 16), asked: isObject, recorded: isBoolean, figures: isObject },
    { why: string(0, 32), refused: string(0, 64) }),
  // the registry's costs.charges answer as it is: the figures of the settled charges
  // (the reply's own cost only when settled), or recorded false while every charge is open: never a 0
  'request.charged': value => chargedOpen(value) || chargedRecorded(value),
  'memory.hidden': shape({ code: exact('forgotten') }, {}, true),
}

export const FRAME_KINDS = Object.freeze([...Object.keys(serverFrames), ...Object.keys(durableData)])

function isServerFrame(frame) {
  if (!isObject(frame)) return false
  const kind = frame.type === 'text' ? (frame.by === 'work' ? 'text.work' : 'text.conversation') : frame.type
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
  return readOnly({ cursor: 0, ignored: 0, drops: {}, closed: {}, plans: {}, requests: {}, order: [], work: {}, approvals: {}, receipts: {}, outputs: {}, notices: [], live: {}, doing: {}, drawing: {}, opening: {}, steps: {} })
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
      if (d.outcome !== 'answer' && state.live[rid]?.part === 'answer' && state.live[rid]?.by === 'conversation') clearLive()
      break
    case 'ack.committed': {
      if (req.ack || req.answer || req.state === 'working' || ended.includes(req.state)) break
      s.requests = withRequest(state, rid, { ack: d.text })
      if (state.live[rid]?.by !== 'work') clearLive()
      break
    }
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
      s.requests = withRequest(state, rid, { answer: { kind: d.kind, text: d.text, writtenBy: d.written_by,
        workItemId: d.work_item_id, form: d.form, control: d.control, cannot: d.cannot, notes: d.notes || [],
        links: d.links || [], outputs: d.outputs || [], option: d.option,
        replyToSeq: d.reply_to_seq }, answerSeq: event.seq })
      clearLive()
      break
    }
    case 'request.state':
      if (d.state === 'received' || ended.includes(req.state)) break
      s.requests = withRequest(state, rid, { state: d.state, failure: d.failure })
      if (ended.includes(d.state) || state.live[rid]?.by === 'conversation') clearLive()
      break
    case 'work.created':
    case 'work.state':
    case 'work.planned':
    case 'work.step': {
      const wid = d.work_item_id
      const prev = Object.hasOwn(state.work, wid) ? state.work[wid] : null
      const w = { id: wid, requestId: rid, steps: {}, ...prev }
      if (rid !== null) s.requests = withRequest(state, rid, { workItemId: wid })
      if (event.type === 'work.created') {
        Object.assign(w, { kind: d.kind, title: d.title, executor: d.executor, budgetUsd: d.budget_usd, state: w.state || 'queued',
          // the item's one identity, filled by the server's stream from board.item_numbers (CONTRACT 18.95 point 2)
          number: Number.isInteger(d.item_number) && d.item_number > 0 ? d.item_number : w.number })
      } else if (event.type === 'work.state') {
        Object.assign(w, { state: d.state, stopping: !!d.stopping, reasonCode: d.reason_code,
          budgetUsd: d.budget_usd, executor: d.executor, waitingOn: d.waiting_on })
      } else if (event.type === 'work.planned') {
        w.steps = Object.fromEntries(d.steps.filter(isObject).map(x => [String(x.n), { ...x }]))
      } else {
        const step = d.step || {}
        w.steps = { ...w.steps, [String(step.n)]: { ...step } }
      }
      s.work = { ...state.work, [wid]: w }
      break
    }
    case 'approval.opened':
    case 'approval.decided': {
      const prior = state.approvals[d.approval_id]
      // Opening and publishing are separate writes. A late opening cannot
      // restore a closed offer or any words removed by a forget.
      if (prior?.decided && event.type === 'approval.opened') break
      const previous = d.closed_reason ? undefined : prior
      const title = typeof d.title === 'string' ? d.title : previous?.title
      s.approvals = { ...state.approvals, [d.approval_id]: { ...previous, ...d, title, requestId: rid,
        eventSeq: event.seq, decided: event.type === 'approval.decided' } }
      break
    }
    case 'receipt.recorded':
      s.receipts = { ...state.receipts, [d.receipt_id]: { ...d, requestId: rid, eventSeq: event.seq } }
      break
    case 'output.added':
      s.outputs = { ...state.outputs, [d.output_id]: { ...d, requestId: rid } }
      break
    case 'form.answered':
      s.requests = withRequest(state, d.form_request_id, { formAnsweredBy: d.by_request_id })
      break
    case 'plan.proposed':
    case 'plan.decided': {
      const previous = Object.hasOwn(state.plans, d.work_item_id) ? state.plans[d.work_item_id] : null
      if (previous && previous.version > d.version) break
      // chat screen slice 1: what the plan card shows (B4's work_plan_data): its title, steps and the most the work may
      // spend once approved, as the database worked it out (plan.ceiling_usd, the approval it sets); never computed here
      const plan = isObject(d.plan) ? d.plan : {}
      const steps = Array.isArray(plan.steps) ? plan.steps.filter(x => isObject(x) && isString(x.title))
        .map(x => ({ n: x.n, title: x.title })) : []
      const usd = v => (Number.isFinite(v) && v >= 0 ? v : null)
      const progress = d.kind === 'continue' && isObject(plan.approval_progress) ? plan.approval_progress : null
      // the needs still open (open true, no value): the questions the card asks while the work waits for an answer
      const needs = Array.isArray(plan.needs) ? plan.needs.filter(x => isObject(x) && x.open === true && !x.value
        && isString(x.key) && x.key).map(x => ({ key: x.key, label: isString(x.label) && x.label ? x.label : x.key,
          ...(typeof x.free === 'boolean' ? { free: x.free } : {}),
          ...(isString(x.kind) && x.kind !== 'free' ? { kind: x.kind } : {}),
          ...(Array.isArray(x.options) ? { options: x.options.filter(v => isString(v) && v) } : {}) })) : []
      s.plans = { ...state.plans, [d.work_item_id]: { requestId: rid, version: d.version, planId: d.plan_id,
        state: d.state, title: isString(plan.title) ? plan.title : null, steps, needs,
        needNotes: Array.isArray(plan.needs) ? plan.needs.filter(n => n?.value && !n.open && isString(n.note)).map(n => n.note) : [],
        ceilingUsd: usd(plan.ceiling_usd), likelyUsd: usd(plan.likely_usd),
        ...(progress ? { progress: { booked: usd(progress.booked_total), limit: usd(progress.authorization_limit),
          why: plan.why === 'tool_outside_plan' ? 'tool' : 'limit' } } : {}),
        pending: event.type === 'plan.proposed' && d.state === 'proposed' } }
      break
    }
    case 'notice':
      s.notices = [...state.notices, d].slice(-20)
      break
    case 'request.charged':
      // the newest stands: a charge settled late writes a second one (chat design R11)
      if (rid === null) break
      s.requests = withRequest(state, rid, { charge: chargeFrom(d, { seq: event.seq }) })
      break
    case 'lookup.done':
      if (rid === null) break
      s.requests = withRequest(state, rid, { lookups: [...(req.lookups || []), { item: d.item, op: d.op,
        asked: d.asked, recorded: d.recorded, refused: d.refused || null }] })
      break
    default:
      return { ...state, cursor: event.seq }
  }
  return s
}

const liveKey = (frame) => [frame.generation ?? 0, frame.attempt ?? 0]
const compareKey = (a, b) => a[0] - b[0] || a[1] - b[1]

function canStream(req, by) {
  if (req?.answer || ended.includes(req?.state)) return false
  const working = req?.ack || req?.state === 'working'
  return by === 'work' ? !!req?.receivedSeq && !!working : !working && !req?.outcome
}

function applyDrop(state, frame) {
  const rid = frame.request_id
  const live = state.live[rid]
  const key = liveKey(frame)
  if (!canStream(state.requests[rid], 'conversation') ||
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
  const by = frame.by ?? 'conversation'
  const live = state.live[rid]
  const key = liveKey(frame)
  const order = live?.key ? compareKey(key, live.key) : 0
  if (!canStream(req, by) || (by === 'work' && state.closed?.[rid]) || (by === 'conversation' && (order < 0 ||
      (Object.hasOwn(state.drops, rid) && compareKey(key, state.drops[rid]) <= 0)))) return { state, gap: false }
  const have = order === 0 && live?.part === frame.part && live.by === by ? live.text : ''
  const length = Array.from(have).length
  if (frame.at > length) return { state, gap: true }
  const text = have + Array.from(frame.text).slice(length - frame.at).join('')
  if (text === have) return { state, gap: false }
  return { state: { ...state, live: { ...state.live, [rid]: { part: frame.part, by, text, key } } }, gap: false }
}

/** A text frame in the contract but for its length: more than MAX_TEXT characters (P4A-SPEC D21). */
function isOverlong(frame) {
  return isObject(frame) && frame.type === 'text' && isString(frame.text) && frame.text.length > MAX_TEXT &&
    isServerFrame({ ...frame, text: 'x' }) && chars(frame.text) > MAX_TEXT
}

/** D21: an over-long text frame is counted and closes those words: they go, and that writer's later words of the same
 *  key (the conversation's) or of the request (the work's) are ignored without a gap until the committed answer, which
 *  has no length limit. Without this, every reconnect would replay the whole text at 0 and be refused again: a loop. */
function closeWords(state, frame) {
  if (frame.by !== 'work') return applyDrop(state, frame)
  const rid = frame.request_id
  if (!canStream(state.requests[rid], 'work')) return state
  const next = { ...state, closed: { ...state.closed, [rid]: true } }
  if (state.live[rid]?.by === 'work') {
    next.live = { ...state.live }
    delete next.live[rid]
  }
  return next
}

export function reduce(state, frame) {
  const got = reduceOf(state, frame)
  return { state: readOnly(got.state), gap: got.gap }
}

function reduceOf(state, frame) {
  if (isDurable(frame)) return { state: applyEvent(state, frame), gap: false }
  if (!isServerFrame(frame)) {
    const counted = { ...state, ignored: state.ignored + 1 }
    return { state: isOverlong(frame) ? closeWords(counted, frame) : counted, gap: false }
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

/** A model question belongs to its author. Side answers name the form that is still open.
 *  A new task ends the previous round. Approval and work controls have their own record. */
export function questionOf(state, rid, { me } = {}) {
  const request = state?.requests?.[rid]
  const { kind, writtenBy, form } = request?.answer ?? {}
  if (!['ask', 'answer'].includes(kind) || writtenBy !== 'conversation' || !form || purposes.includes(form.purpose) ||
      !Array.isArray(form.fields)) return null
  const fields = form.fields.filter(f => typeof f?.label === 'string' && f.label.trim())
    .map(f => ({ key: String(f.key || ''), label: f.label, free: f.free, kind: String(f.kind || 'text'),
      options: Array.isArray(f.options) ? f.options.filter(o => typeof o === 'string' && o) : [] }))
  // A side answer records the original form id. Pause controls during an outstanding send.
  const latest = Object.values(state.requests).reduce((last, r) =>
    r && isMine(r, me) && r.seq > last.seq ? r : last, request)
  const open = latest === request || latest.answer?.notes?.some(n => n?.open_ask === rid)
  const answered = !formOpen(state, rid)
  return { fields, title: form.title, answered, canPick: isMine(request, me) && !!open && !answered, round: latest.seq }
}

/** Only the last server pointer on my latest answer can be acted on, including after stream replay. */
export function confirmationOf(state, rid, me) {
  const request = state?.requests?.[rid]
  if (!isMine(request, me) || !request.answer?.notes?.some(n => n?.open_confirmations)) return null
  const latest = Object.values(state.requests).reduce((last, r) =>
    isMine(r, me) && r.answer && r.seq > last.seq ? r : last, request)
  // Once received, the next request replaces the outbox entry. Wait for its
  // answer to say whether the pointer is still open before offering it again.
  if (Object.values(state.requests).some(r => isMine(r, me) && r.seq > latest.seq &&
    !r.answer && !ended.includes(r.state) && !r.workItemId)) return null
  const refs = latest.answer.notes?.find(n => n?.open_confirmations)?.open_confirmations
  const ref = Array.isArray(refs) && refs.at(-1)
  return ref?.id === rid && ref.kind ? { question: rid, kind: ref.kind } : null
}

/** The dot's reason; the legacy writer's `old_runtime` is accepted but never explained (no dot, D15). */
export function whyOf(request) {
  const reason = request?.routing?.reason
  return (request?.ack || request?.answer) && reasons.includes(reason) ? reason : null
}

/** The ONE rule of "this form is open" (B5-P3B-2, DESIGN S5; the database's kalmex_private.front_form_open): no
 *  request answers it, or the request that answered it failed before any outcome (the tap is born whole on the server,
 *  so such a tap did nothing). Every place that asks reads this: the choices, the ask's view, the tap's look and its
 *  `superseded` fact, the ask's line. */
export function formOpen(state, formId) {
  const by = state?.requests?.[formId]?.formAnsweredBy
  return !by || tapDidNothing(state.requests[by])
}

/** The one test behind formOpen: a tap request that failed before any outcome did nothing. */
export const isFailed = (req) => req?.state === 'failed'   // the one place that reads a request's failed state for the screens outside the row model
export const tapDidNothing = (req) => req?.state === 'failed' && !req.outcome

/** A tap of this form failed on the server before any outcome and the form is open again (the line under the
 *  choices, CONTRACT 18.54): read from the stream only (the form answered by it, or its own request named failed).*/
export function tapFailedOf(state, formId) {
  if (!formOpen(state, formId)) return false
  return Object.values(state?.requests || {}).some(r => r.origin === 'form' && r.originRef === formId && tapDidNothing(r))
}

/** The text key of a failed request's own line when it has its own (B5-P3B-2: a request the ledger could not count,
 *  failure code usage_unavailable, says the plain line of 503 usage_unavailable; a tap that failed before any outcome
 *  says the tap line, CONTRACT 18.86 point 7), else null: the column then says the failure's plain key (B3,
 *  `hud.chat2.failure.<plain_key>`). */
export function failureKeyOf(req) {
  if (req?.failure?.code === 'usage_unavailable') return WORDS.usageUnavailable
  if (req?.failure?.code === 'model_not_allowed') return refusalKey(req.failure.code)
  return req?.origin === 'form' && tapDidNothing(req) ? WORDS.tapFailed : null
}

/** When an item was ASKED (the fact its number is ordered by), in the business's own formats:
 *  the time when it was asked today on the business's clock, else the day and the time. The text key and its values. */
export function askedWords(formats, asked, now = new Date()) {
  if (formats.dayKey(asked) === formats.dayKey(now)) return { key: 'hud.chat2.item.asked', values: { time: formats.time(asked) } }
  return { key: 'hud.chat2.item.askedDay', values: { day: formats.dayMonth(asked), time: formats.time(asked) } }
}

/** The parts of the text beside an item's button, in order: catalog words ({key, values}) and the title slot
 *  ({title, quoted}). The title is never given to the translation function (it can never be expanded as a template);
 *  the screen draws the whole slot, its quotes included, in one isolate (titleClosers). */
export function itemNoteParts(note, formats, now = new Date()) {
  const parts = []
  const sep = () => { if (parts.length) parts.push({ key: 'hud.chat2.item.separator' }) }
  if (note.title) parts.push({ title: note.title, quoted: true })
  if (note.outside) { sep(); parts.push({ key: 'hud.chat2.item.outside' }) }
  if (note.asked) {
    try { const said = askedWords(formats, note.asked, now); sep(); parts.push(said) } catch { /* no time shown */ }
  }
  return parts
}

const OPENS_ISOLATE = new Set([0x2066, 0x2067, 0x2068])
/** The closers a title needs so that it ends where its slot ends (fix round 3, L1): one U+2069 for every isolate the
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

/** The number of a work item as the stream told it (the one identity), or null. */
export const itemNumberOf = (state, wid) => state?.work?.[wid]?.number ?? null

export function choicesOf(state, rid, { me, tapped } = {}) {
  const request = state.requests[rid]
  const { kind, writtenBy, form } = request?.answer ?? {}
  if (kind !== 'ask' || writtenBy !== 'conversation' || !purposes.includes(form?.purpose) ||
      form.fields.length !== 1 || form.fields[0].kind !== 'choice') return null
  const { form_id: formId, purpose, action = null } = form
  const labels = form.fields[0].options
  if (!labels?.length || labels.length > 10) return null
  const notes = Array.isArray(form.item_notes) ? form.item_notes : []
  return { formId, purpose, action, options: labels.map((label, index) => ({ index, label, note: notes[index] || null })),
    tappable: isMine(request, me) && formOpen(state, formId) && !tapped?.has(formId) }
}

/** One answer of the registry's costs.charges `one` (services/registry/look.py charge: `request.charged`, or the same
 *  read through GET /brain/v2/requests/{rid}/charge) as the request's charge: the SETTLED LEDGER TOTAL of the whole
 *  request (`total_usd`: the conversation's charges and the work's, services/usage/ledger.py request_cost), the models
 *  of every part, and how many charges are still open. An answer that is not one of the contract's two shapes is
 *  nothing recorded (no mark, never $0). */
function chargeFrom(d, extra) {
  if (chargedOpen(d)) return { recorded: false, usd: null, about: false, open: d.open, models: [], ...extra }
  if (chargedRecorded(d)) {
    const work = d.parts.find(part => part?.part === 'work')
    return { recorded: true, ...(work?.open === 0 && Number.isFinite(work.cost_usd) ? { workUsd: work.cost_usd } : {}),
      usd: d.total_usd, about: d.basis === 'estimated', open: d.open,
      models: d.models.map(m => m.model), ...extra }
  }
  return { none: true, models: [], ...extra }
}

/** The request's charge as the one read answered it when fetched (the runtime reads it once a work answered, S18 -
 *  WORK-HANDOFF-S1-FIX M1): it stands over every mark the stream wrote before the work's answer.*/
export function withCharge(state, rid, body) {
  if (!Object.hasOwn(state.requests, rid)) return state
  return readOnly({ ...state, requests: withRequest(state, rid, { charge: chargeFrom(body, { fetched: true }) }) })
}

/** The charge covers the whole request: a request without work, or one whose work answered and whose mark was read
 *  after that answer (a fetched read, or a stream mark later than the answer). */
const coversAll = (request, c) => !request.workItemId || (!!request.answer && (!!c.fetched || c.seq > request.answerSeq))

/** Replayed estimates can predate a provider receipt. A work charge also
 *  needs a fresh read if the mark only covers its acknowledgement. */
export function needsCharge(request) {
  if (!request?.answer) return false
  const c = request.charge
  return (!!request.workItemId && !(c && coversAll(request, c))) || (!c?.fetched && !!(c?.about || c?.open))
}

// A work approval covers the work part only. The reply dot includes the conversation too.
export function settledWorkCost(request) {
  const c = request?.charge
  return request?.workItemId && request.answer && c?.recorded && coversAll(request, c) &&
    !c.open && !c.about && c.workUsd > 0 ? c.workUsd : null
}

/** THE cost shown about a request (S18 - WORK-HANDOFF-S1-FIX M1; the reply dot's price mark and its popover): the
 *  settled ledger total of the whole request, the conversation's charges and its work's, with the models of every
 *  part in call order without repeats. `open` (not settled yet) while any charge is open, while the request's work has
 *  not answered, or until a mark read after its answer arrives: never a partial figure (the conversation's part alone,
 *  or the work's answer alone). Null when nothing is recorded: never a cost of zero. */
export function costOf(request) {
  const c = request?.charge
  if (!c || !(request?.ack || request?.answer)) return null
  const models = [...new Set(c.models)]
  if (!coversAll(request, c)) return { usd: null, about: false, open: true, models }
  if (c.none) return null
  const open = c.recorded === false || c.open > 0 || c.usd === null
  return { usd: open ? null : c.usd, about: c.about, open, models }
}

// A leased delegate records the job model that will run and the business default it skipped.
export function workDefaultFallbackOf(req) {
  const work = req?.routing?.work
  if (req?.outcome !== 'delegate' || !req.ack || !['kalmex', 'allowance'].includes(work?.layer) ||
      typeof work.model !== 'string' || !Array.isArray(work.dropped)) return null
  const skipped = work.dropped.find(d => d?.layer === 'business' && d.reason === 'no_key' &&
    typeof d.model === 'string' && d.model !== work.model)
  if (skipped) return { chosen: skipped.model, model: work.model }
  return work.layer === 'allowance' ? { model: work.model } : null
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
  if (!(request?.ack || request?.answer) || !Array.isArray(routing?.dropped)) return []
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
  if (!(request?.ack || request?.answer) || routing?.reason !== 'fallback') return null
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
  .filter(r => r.authorId === authorId && r.seq < before && (r.ack || r.answer) && r.routing?.conversation)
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

/** Whether this request waits for the reply above it before it is answered: its own
 *  lookup slip says so (`lookup.done`, item chat.reply, written when the wait began) and it has no answer yet. */
export function waitsForReplyOf(request) {
  return !request?.answer && (request?.lookups || []).some(x => x.item === 'chat.reply' && x.op === 'wait')
}

/** The lookups a reply made that read something (refused slips read nothing), in order. */
export function lookupsOf(request) {
  return (request?.lookups || []).filter(x => !x.refused && x.op !== 'reading')
}

/** How the Checking line of request `rid` ends, read from the records by the row model (moved here from
 *  useChatRuntime.js, S18 - WORK-HANDOFF-S4-FIX: no screen module reads a recorded state): 'stopped' (its work was
 *  asked to stop, or it or its work ended stopped or failed), 'words' (something of it is on the screen), 'ended' (an
 *  answer or an ended request without words), else null. */
export function checkingEndOf(state, rid) {
  const req = state.requests[rid]
  if (!req) return null
  const work = state.work[req.workItemId]
  const answer = req.answer
  const quit = ['failed', 'stopped']
  const workTitle = workIsActive(req, work) ? work.title : null
  // a message that waits for the reply above says so with its own line, so Checking ends and the Stop shows
  const words = [answer?.text, req.ack, state.live[rid]?.text, workTitle].some(value => value?.trim()) ||
    openApprovals(state, rid).length > 0 || waitsForReplyOf(req) || !!state.drawing?.[rid]
  if (work?.stopping || quit.includes(req.state) || quit.includes(answer?.kind) || (quit.includes(work?.state) && !answer)) {
    return 'stopped'
  }
  if (words) return 'words'
  return answer || ['answered', 'done', 'stopped', 'failed'].includes(req.state) ? 'ended' : null
}

/** The request ended with what it was asked for (answered, or its work done): the orb's "finished" (S18 -
 *  WORK-HANDOFF-S4-FIX: the row model reads a recorded state; no screen does).*/
export const requestCompleted = (request) => ['answered', 'done'].includes(request?.state)

/** The request ended without what it was asked for (failed, or stopped by the person). */
export const requestQuit = (request) => ['failed', 'stopped'].includes(request?.state)

/** What a recorded work item is doing, by the one table of a work's state (workState.js, S18 - WORK-HANDOFF-S4), for
 *  the modules that act on it without drawing it: Stop's look (outgoing.js). */
export const workStoppable = (work) => !!work && stateOfItem(work).stoppable
export const workDone = (work) => !!work && stateOfItem(work).done

/** An action whose yes started a background job. */
export const startedJob = (action) => action?.tool === 'start_job' && action.state === 'done'

/** A background job as its card or its steps carry it ({ state }), by the same one table: a job is a work item, and the
 *  card's `waiting` is what the list of work calls waiting for approval (backend services/mind/jobs.py on_screen). */
export function jobLife(job) {
  const work = job && { state: job.state === 'waiting' ? 'waiting_approval' : job.state }
  return stateOfItem(work)
}

/** The request's work is open (workState.js, the one table of a work's state on every screen) and its request has no
 *  answer yet. */
export function workIsActive(request, work) {
  return !!work && stateOfItem(work).open && !request.answer && !ended.includes(request.state)
}

/** A person's received answer can be stopped while waiting or streaming, before any outcome or work. */
export function canStopAnswer(state, rid, { me } = {}) {
  const request = state.requests[rid]
  if (!isMine(request, me) || request.answer || request.ack || request.outcome || request.workItemId ||
      (request.state || 'received') !== 'received') return false
  return request.origin === 'person' || request.origin === 'retry' || !!state.live?.[rid] || waitsForReplyOf(request)
}

/** The request's view (P4A-SPEC 3), the only place a view is decided. `items` (the outbox's live items) and `ended`
 *  (its ended ones) give a tap's ask view by `lookOf` (B5-OUT1); `item` and `tapped` (a Set of form ids) are the
 *  lower form the table walks use. */
export function viewOf(state, rid, { me, item, tapped, items, ended: endedItems } = {}) {
  const request = state.requests[rid]
  const own = item ?? (items || []).find(i => i.id === rid)
  if (!request?.receivedSeq) return own?.status === 'failed' ? 'failed' : 'sending'
  if (request.answer) {
    // form.answered ends only an open choice ask (confirm, tapped); in every other view it keeps (P4A-SPEC 4)
    const choice = choicesOf(state, rid, { me, tapped })
    let sent = !!tapped?.has(choice?.formId)
    if (choice && (items || endedItems)) {
      const ask = lookOf(tapOf(choice.formId, items, endedItems), state)?.askView
      if (ask === 'answered') return 'answered'
      sent = ask === 'tapped'
    }
    if (choice && isMine(request, me) && formOpen(state, choice.formId)) return sent ? 'tapped' : 'confirm'
    return 'answered'
  }
  if (request.state === 'failed') return 'failed'
  if (ended.includes(request.state)) return 'answered'
  if (request.ack || request.state === 'working') return 'working'
  if (request.outcome) return 'decided'
  return state.live[rid] ? 'words' : 'waiting'
}

/** The chat column's rows, in order (CONTRACT section 4 point 4): each request at its seq with its message, its ack
 *  and the words being written, and its answer under it, always (owner ruling of 26 Nov, S18 - WORK-HANDOFF-S1). An
 *  answer that came after newer requests also gets a notice at the bottom that jumps to it (`late`), until the person
 *  sends something after it. An answer is drawn once, under its own question; never between a newer question and its
 *  answer. */
export function columnRows(state) {
  const requests = state.order.map(id => state.requests[id]).filter(Boolean).sort((a, b) => (a.seq || 0) - (b.seq || 0))
  const rows = []
  const late = []
  requests.forEach((req, i) => {
    const answeredLate = !!req.answer && requests.slice(i + 1).some(r => (r.receivedSeq || 0) < (req.answerSeq || 0))
    // S18 - WORK-HANDOFF-S1-FIX3: the row's state words, derived here from its OWN request's record by the one
    // producer (workState.js stateOf); a component draws this field and nothing else for a work's state
    rows.push({ key: req.id, request: req, live: state.live[req.id] || null, answerHere: !!req.answer,
      stateWord: stateOf(state, req.id) })
    const seenSince = requests.some(r => (r.receivedSeq || 0) > (req.answerSeq || 0))
    if (answeredLate && !seenSince) late.push({ key: `${req.id}:late`, request: req, late: true, at: req.answerSeq })
  })
  late.sort((a, b) => a.at - b.at)
  return readOnly(rows.concat(late))
}

/** The actions of a request (receipts of it), for the small "n actions" mark. */
export function actionsOf(state, requestId) {
  return Object.values(state.receipts).filter(r => r.requestId === requestId)
}

// Older receipt events carry the stored status beside the provider's actual outcome.
export function actionCodeOf(said) {
  const status = said.state || said.status
  const outcome = said.action_outcome || said.outcome
  const reason = said.reason_code || said.error_code || said.code
  if (status === 'unknown' || outcome === 'unknown') {
    return ['action_timeout', 'not_confirmed', 'uncertain'].includes(reason) ? reason : 'unknown'
  }
  // an offer that closed with its work (stopped or forgotten) ran out of no time
  if (status === 'expired' && reason === 'work_closed') return reason
  if (['rejected', 'expired', 'stopped'].includes(status)) return status
  if (outcome === 'waiting' && ['running', 'done', 'failed'].includes(status)) return 'waiting_provider'
  if (status === 'done' && outcome === 'failed') return reason || 'failed'
  if (status === 'done' && !['sent', 'done'].includes(outcome)) return 'unknown'
  if (status === 'pending') return 'waiting_approval'
  return reason || status || outcome
}

/** When a receipt and a decision describe the same approval, show its latest recorded outcome. */
export function actionRowsOf(state, requestId) {
  const latest = new Map()
  for (const receipt of actionsOf(state, requestId)) {
    const id = receipt.allowed_by?.approval_id
    const key = id ? 'approval:' + id : 'receipt:' + receipt.receipt_id
    const previous = latest.get(key)
    const closed = item => !['waiting_approval', 'running', 'paused', 'asked'].includes(item.told?.state || item.status)
    if (!previous || (closed(receipt) !== closed(previous) ? closed(receipt) : receipt.eventSeq > previous.eventSeq)) {
      latest.set(key, receipt)
    }
  }
  const actions = [...latest.values()]
  const decisions = Object.values(state.approvals).filter(a => a.requestId === requestId && a.decided)
  // an action's own card shows its end: its line in the Action log is not said a second time
  const cards = new Set((state.requests[requestId]?.actions || []).map(a => a.action_id))
  const receipts = actions.filter(r => !cards.has(r.allowed_by?.approval_id) && !decisions.some(a =>
    r.allowed_by?.approval_id === a.approval_id &&
    !['action_timeout', 'not_confirmed', 'uncertain', 'unknown'].includes(actionCodeOf(r.told || r)) &&
    (a.eventSeq > r.eventSeq ||
      (['rejected', 'expired'].includes(a.state) && actionCodeOf(r.told || r) === 'failed'))))
  const settled = decisions.filter(a => !receipts.some(r => r.allowed_by?.approval_id === a.approval_id))
  return { receipts, settled }
}


/** The ceiling the request's work runs under (S18.310, the one start rule): its newest version once approved, by its
 *  author or by the business's ask amount, as the database worked it out (plan.ceiling_usd); null without one. Every
 *  kind of work has it, so the work line shows "up to" for every kind; never computed here. */
export function ceilingOf(state, requestId) {
  const wid = state.requests[requestId]?.workItemId
  const plan = wid && Object.hasOwn(state.plans, wid) ? state.plans[wid] : null
  return plan && plan.state === 'approved' && plan.ceilingUsd !== null ? plan.ceilingUsd : null
}

/** Approvals still open of a request (one line each, with Approve and Reject; their window is B7's).*/
export function openApprovals(state, requestId) {
  return Object.values(state.approvals).filter(a => a.requestId === requestId && (!a.state || a.state === 'pending') && !a.decided)
}
