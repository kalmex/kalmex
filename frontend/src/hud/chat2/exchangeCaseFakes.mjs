// S28 - CHAT-EXCHANGE-WINDOW fix 2: the kinds of answer part come from the data contract, never from the screen's code.
//
// `contractKinds()` reads them from docs/evidence/b5/frames.schema.json, the one contract both sides read (the backend's
// validator backend/tests/b5_frames.py and the screen's frameContract.mjs): every durable event type and every server
// frame that acts in a view, every value of every enum of their fields (nested fields and array items included), and
// every part of `answer_parts.open` (a part the screen draws from a field the contract leaves open). `carried(frames)`
// says which kinds a stream of frames holds. CASES is every case the screen is drawn with: exchange.test.mjs fails on
// a kind no case carries, and the exchange.browser.*.test.mjs files (through exchangeBrowser.mjs) draw every case in a real browser and fail on a box drawn
// inside an exchange window. Tests only; nothing here is built into the app. Node only (the frames are checked
// against the contract as they are built: eventFakes.mjs refuses one the screen would ignore).
import { SCHEMA, kindOf } from './frameContract.mjs'
import { drop, ev, LEGACY_ROUTING, received, routing, words, workWords } from './eventFakes.mjs'
import { OUTBOX_PREFIX } from '../../lib/keptOutbox.js'

// ------------------------------------------------------------------ the kinds, from the contract

const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)
/** A server frame that acts in a view (ready, again and keepalive act only on the connection). */
const inAView = (spec) => (spec.acts_in || []).some(a => a !== 'connection')

/** Every closed list of the contract: its path ("answer.committed.form.fields[].kind") to its values (enum and
 *  receiver_enum together, as the screen's receiver accepts them). */
export function contractEnums(schema = SCHEMA) {
  const out = {}
  const walk = (path, field) => {
    if (!isObject(field)) return
    if (Array.isArray(field.enum)) out[path] = [...field.enum, ...(field.receiver_enum || [])]
    for (const [k, v] of Object.entries(field.fields || {})) walk(`${path}.${k}`, v)
    if (field.items) walk(`${path}[]`, field.items)
  }
  for (const [kind, spec] of Object.entries(schema.server_frames)) {
    if (!inAView(spec)) continue
    for (const [k, v] of Object.entries(spec.fields || {})) if (k !== 'type') walk(`${kind}.${k}`, v)
  }
  for (const [type, spec] of Object.entries(schema.durable_events)) {
    for (const [k, v] of Object.entries(spec.data || {})) walk(`${type}.${k}`, v)
  }
  return out
}

/** Every kind of answer part the backend can send: name to what it is. */
export function contractKinds(schema = SCHEMA) {
  const kinds = new Map()
  for (const [kind, spec] of Object.entries(schema.server_frames)) if (inAView(spec)) kinds.set(`frame ${kind}`, spec.sent_by || '')
  for (const [type, spec] of Object.entries(schema.durable_events)) kinds.set(`event ${type}`, (spec.acts_in || []).join('; '))
  for (const [path, values] of Object.entries(contractEnums(schema))) for (const v of values) kinds.set(`${path}=${v}`, `a value of ${path}`)
  for (const [name, part] of Object.entries(schema.answer_parts.open)) kinds.set(`open ${name}`, `${part.event} ${part.path}: ${part.what}`)
  return kinds
}

/** The values at a path of the contract's form ("notes[].draft.offers[]") in an object. */
export function valuesAt(value, path) {
  let now = [value]
  for (const step of path.split('.')) {
    const many = step.endsWith('[]')
    const key = many ? step.slice(0, -2) : step
    now = now.flatMap(v => (isObject(v) && Object.hasOwn(v, key) ? [v[key]] : []))
    if (many) now = now.flatMap(v => (Array.isArray(v) ? v : []))
  }
  return now.filter(v => v !== null && v !== undefined)
}

/** The kinds a stream of frames carries. */
export function carried(frames, schema = SCHEMA) {
  const enums = contractEnums(schema)
  const out = new Set()
  for (const frame of frames) {
    const kind = kindOf(frame)
    if (!kind) continue
    const durable = Object.hasOwn(schema.durable_events, kind)
    out.add(durable ? `event ${kind}` : `frame ${kind}`)
    const body = durable ? frame.data : frame
    for (const [path, values] of Object.entries(enums)) {
      if (!path.startsWith(`${kind}.`)) continue
      for (const v of valuesAt(body, path.slice(kind.length + 1))) if (values.includes(v)) out.add(`${path}=${v}`)
    }
    if (!durable) continue
    for (const [name, part] of Object.entries(schema.answer_parts.open)) {
      if (part.event !== kind) continue
      const got = valuesAt(body, part.path)
      if (part.equals === undefined ? got.length : got.includes(part.equals)) out.add(`open ${name}`)
    }
  }
  return out
}

// ------------------------------------------------------------------ the cases

const answer = (seq, rid, kind, text, extra = {}) => ev(seq, 'answer.committed', rid, { kind, text, text_chars: text.length,
  notes: [], links: [], outputs: [], option: '', cost_usd: null, ...extra })
const talk = (rid, q, text, { extra = {}, kind = 'answer', route = routing(), basis = null, outcome = 'answer', got = {} } = {}) => [
  received(1, rid, q, got), ev(2, 'request.outcome', rid, { outcome, basis, routing: route }), answer(3, rid, kind, text, extra),
  ev(4, 'request.state', rid, { state: 'answered' })]
const charged = (seq, rid, basis = 'measured') => ev(seq, 'request.charged', rid, { recorded: true, total_usd: 0.004, basis, open: 0,
  charges: 1, parts: [{ part: 'chat', cost_usd: 0.004 }], models: [{ part: 'chat', provider: 'anthropic', model: 'claude-sonnet-5-5', cost_usd: 0.004 }], cost_usd: 0.004 })
const created = (seq, extra = {}) => ev(seq, 'work.created', 'q1', { work_item_id: 'w1', title: 'Solar tenders', ...extra })
const workState = (seq, state, extra = {}) => ev(seq, 'work.state', 'q1', { work_item_id: 'w1', state, ...extra })
const WORK = (route = routing(), made = {}) => [received(1, 'q1', 'Find tenders'), ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: route }),
  ev(3, 'ack.committed', 'q1', { text: 'On it.' }), created(4, made),
  ev(5, 'request.state', 'q1', { state: 'working' }), workState(6, 'running')]
const workIn = (state, made = {}, extra = {}) => [...WORK(routing(), made).slice(0, 5), workState(6, state, extra)]
const REPORT = '# Bakery waste\n\nBake to demand. Count what is left each day.\n\n## Steps\n\n- Count\n- Cut\n- Give'
const DRAFT = 'Here is a draft.\n\nDear Dana, the cake is ready on Friday.'
const SOURCE_SAY = 'Here is the order for Dana Levi. Nothing was sent.'
const SOURCE_BODY = 'Hello Dana,\n\nWe would like to order 250 kg of rye flour at 1.92 USD per kg, 480.00 USD in total.\n\nKind regards,\nCypress Bakery'
const SOURCE_LINES = "1.92 USD - from Dana Levi's email of 2 Dec (dana@levi-mill.example). This email is not from the person this draft goes to.\n\n480.00 USD = 250 x 1.92 USD."
const SOURCE_ANSWER = `${SOURCE_SAY}\n\n${SOURCE_BODY}\n\n${SOURCE_LINES}`
const draftNote = () => ({ draft: { for: 'Dana', start: 18, end: DRAFT.length } })
const form = (id, purpose = 'confirm', action = 'stop', extra = {}) => ({ form_id: id, title: 'Confirm', for_tool: null, work_item_id: 'w1', purpose, action,
  fields: [{ key: 'confirm', kind: 'choice', required: true, options: ['Stop Solar tenders', 'Not now'] }], ...extra })
const FIELDS = [{ key: 'date', label: 'Which day?', kind: 'date', required: true },
  { key: 'budget', label: 'What budget?', kind: 'choice', options: ['Small', 'Large'], required: false },
  { key: 'name', label: 'Whose name is on the stand?', kind: 'text', required: false },
  { key: 'who', label: 'Who opens the door?', kind: 'person', required: false },
  { key: 'time', label: 'At what time?', kind: 'time', required: false },
  { key: 'amount', label: 'How much for prizes?', kind: 'amount', required: false }]
const OUTPUT_KINDS = ['document', 'spreadsheet', 'image', 'video', 'draft']
const DOCUMENT = (outputs) => [...WORK(), ...outputs.map((o, i) => ev(7 + i, 'output.added', 'q1', { output_id: o.id, kind: o.kind,
  title: o.title, result_id: o.result_id })), answer(7 + outputs.length, 'q1', 'result', REPORT, { written_by: 'work', work_item_id: 'w1', outputs }),
workState(8 + outputs.length, 'done'), ev(9 + outputs.length, 'request.state', 'q1', { state: 'done' })]
const PLAN = (extra = {}, plan = {}) => [...WORK(), ev(7, 'work.planned', 'q1', { work_item_id: 'w1', steps: [{ n: 1, title: 'Search' }] }),
  ev(8, 'plan.proposed', 'q1', { plan_id: 'p1', work_item_id: 'w1', version: 1, kind: 'plan',
    state: 'proposed', plan: { title: 'Solar tenders', steps: [{ n: 1, title: 'Search' }], ...plan }, cost: { low_usd: 0.1, high_usd: 0.3 }, ...extra }),
  workState(9, 'waiting_approval')]
const outbox = (items) => ({ [`${OUTBOX_PREFIX}c1`]: JSON.stringify(items) })
const RESULT = { id: 'r1', title: 'Bakery waste', answer: REPORT, shared: false, can_share: true }

// every case of the screen: what it is, the mark it draws (a data-testid or a data-hud), its frames, and
//   gold: the window is gold (a decision waits); between: drawn between windows, not in one;
//   setup: outbox (this browser's kept outbox, before the screen opens), hang (the server never answers a send),
//          results (GET /history/results/<id>); act: what the person does first ({ type: words }: types and sends)
const actionCard = (state, n) => ({ action_id: `a${n}`, tool: 'create_task', title: 'Add a task', state, outside: [], always: false,
  fields: [{ key: 'title', label: 'What', value: `Task ${n}`, choices: null }],
  result: state === 'waiting' ? null : { text: 'The end of it.', link: null } })

const RUNNING_JOB = { action_id: 'j1', tool: 'start_job', title: 'Work in the background', seen: 's', outside: [], always: false, state: 'done', result: null,
  undo: false, undone: false, by_itself: false, fields: [{ key: 'title', label: 'Title', value: 'Compare flour prices', choices: null }], job: { state: 'running' } }
const RUNNING_STEPS = (id) => ['think', 'think', 'think'].map((kind, i) => ({ type: 'step', request_id: id,
  step: { n: i + 1, kind, state: i < 2 ? 'done' : 'running', round: i + 1, at: i * 900, ms: 900 } }))

export const CASES = {
  replaceRule: { what: 'a held answer rule change', mark: { testid: 'chat2-answer-text' },
    frames: talk('q1', 'Keep answers to five sentences.', 'Your two-sentence limit is still in place.\n\nReplace "answer with 2 sentences" with "Five sentences"? Reply yes or press Confirm.',
      { extra: { notes: [{ open_confirmations: [{ id: 'q1', seq: 1, kind: 'style_confirm' }] }] } }) },
  words: { what: 'the answer\'s words, committed, with the reply dot\'s model, cost and Looked up line', mark: { testid: 'chat2-answer-text' },
    frames: [...talk('q1', 'Hello', 'Hello there.', { basis: 'social', route: routing('conversation_fixed', { chosen: 'chosen_by_person' }),
      extra: { cost_usd: 0.004, cost_basis: 'measured' } }),
    ev(5, 'lookup.done', 'q1', { item: 'costs.charges', op: 'read', asked: {}, recorded: true, figures: {} }), charged(6, 'q1'),
    ev(7, 'notice', 'q1', { code: 'saved' }), ev(8, 'memory.hidden', null, { code: 'forgotten' })] },
  table: { what: 'a table in the answer', mark: { hud: 'msg-table' },
    frames: [...talk('q1', 'Sales?', 'Sales by week:\n\n| Week | Sales |\n|---|---|\n| 1 | 18 |\n| 2 | 21 |', { basis: 'chat',
      route: routing('stepped_up_rule') }), charged(5, 'q1', 'estimated')] },
  list: { what: 'a list in the answer', mark: { hud: 'msg-list' }, frames: talk('q1', 'What worked?', 'What worked:\n\n- the offer\n- the quotes\n- repeat orders',
    { basis: 'board', route: routing('stepped_up_unsure', { chosen: 'chosen_by_business' }) }) },
  draft: { what: 'a draft for someone else, quoted, with Copy', mark: { testid: 'chat2-draft' },
    frames: talk('q1', 'Draft Dana a message', DRAFT, { basis: 'abilities', route: routing('fallback', { fallback_from: 'claude-opus-5-5@high' }),
      extra: { notes: [draftNote()], cost_usd: 0.003, cost_basis: 'estimated' } }) },
  // S18.325: a draft with an amount taken from a mail: the lines under it (Kalmex's own words) say where it comes from
  draftSource: { what: 'a draft with an amount from a mail: the source line and the sum under the draft', mark: { testid: 'chat2-draft' },
    frames: talk('q1', 'Write Dana an order for 250 kg at the price in their last email', SOURCE_ANSWER, { basis: 'knowledge',
      extra: { notes: [{ draft: { for: 'Dana Levi', start: SOURCE_SAY.length + 2, end: SOURCE_SAY.length + 2 + SOURCE_BODY.length } }] } }) },
  held: { what: 'an answer whose record holds a note (kept as data, nothing said)', mark: { testid: 'chat2-answer-text' },
    frames: talk('q1', 'What did flour cost?', 'Flour cost 40 a sack.', { extra: { notes: [{ kind: 'reply', code: 'part_not_covered', steps: [2] }] } }) },
  document: { what: 'a report or a long work result: title, first lines, Open, Share', mark: { testid: 'chat2-document' },
    frames: [...DOCUMENT([{ id: 'o1', kind: 'document', title: 'Bakery waste', result_id: 'r1' }]),
      ev(12, 'request.charged', 'q1', { recorded: false, why: 'open', open: 1 })], setup: { results: { r1: RESULT } } },
  documents: { what: 'one answer with an output of every kind, each its own card', mark: { testid: 'chat2-document' },
    frames: DOCUMENT(OUTPUT_KINDS.map((kind, i) => ({ id: `o${i + 1}`, kind, title: `Output ${i + 1}`, result_id: `r${i + 1}` }))),
    setup: { results: Object.fromEntries(OUTPUT_KINDS.map((_, i) => [`r${i + 1}`, { ...RESULT, id: `r${i + 1}`, title: `Output ${i + 1}` }])) } },
  approval: { what: 'an action held for the person\'s approval: what is approved, the outside line, its recipients', mark: { testid: 'chat2-approval' },
    gold: true, frames: [...WORK(), ev(7, 'approval.opened', 'q1', { approval_id: 'a1', title: 'Send the offer',
      summary: 'To: dana@example.com\nSubject: The offer\n\nDear Dana, here is the offer for Friday.',
      note: 'This draft uses text Kalmex read on a website.',
      recipients: [{ value: 'dana@example.com', source: 'person' }] })] },
  approvalSource: { what: 'a draft save held for approval: the lines of where its amounts come from are part of what is approved', mark: { testid: 'chat2-approval' },
    gold: true, frames: [...WORK(), ev(7, 'approval.opened', 'q1', { approval_id: 'a1', title: 'Save a reply draft in Gmail',
      summary: `To: dana@levi-mill.example\nText: ${SOURCE_BODY}\nWhere the amounts come from:\n${SOURCE_LINES.replace('\n\n', '\n')}`,
      note: 'Prepared after reading the e-mail from Dana Levi, which can hold text from outside your business. Check it before you approve.',
      recipients: [{ value: 'dana@levi-mill.example', source: 'person' }] })] },
  approvalDecided: { what: 'an approval decided: the card ends, the foot counts the action done', mark: { testid: 'chat2-actions' },
    frames: [...WORK(), ev(7, 'approval.opened', 'q1', { approval_id: 'a1', title: 'Send the offer' }),
      ev(8, 'approval.decided', 'q1', { approval_id: 'a1', decision: 'approve' }),
      ev(9, 'receipt.recorded', 'q1', { receipt_id: 'rc1', status: 'done', kind: 'email.send' }),
      answer(10, 'q1', 'result', 'The offer was sent to Dana.', { written_by: 'work', work_item_id: 'w1' }),
      workState(11, 'done'), ev(12, 'request.state', 'q1', { state: 'done' })] },
  plan: { what: 'a plan of an earlier version, left waiting: one line, nothing to press', mark: { testid: 'chat2-prior-work' }, frames: PLAN() },
  planApproved: { what: 'a plan of an earlier version, approved then', mark: { testid: 'chat2-prior-work' },
    frames: [...PLAN(), ev(10, 'plan.decided', 'q1', { plan_id: 'p1', work_item_id: 'w1', version: 1, kind: 'plan', state: 'approved',
      plan: { title: 'Solar tenders', steps: [{ n: 1, title: 'Search' }] } }), workState(11, 'running')] },
  continue: { what: 'a money Continue of an earlier version, left waiting', mark: { testid: 'chat2-prior-work' },
    frames: PLAN({ kind: 'continue', version: 2 }, { why: 'more_than_planned', approval_progress: { booked_total: 0.07, authorization_limit: 0.63 },
      ceiling_usd: 0.854982 }) },
  continueApproved: { what: 'a money Continue of an earlier version, approved then', mark: { testid: 'chat2-prior-work' },
    frames: [...PLAN({ kind: 'continue', version: 2 }, { approval_progress: { booked_total: 0.07, authorization_limit: 0.63 } }),
      ev(10, 'plan.decided', 'q1', { plan_id: 'p1', work_item_id: 'w1', version: 2, kind: 'continue', state: 'approved',
        plan: { title: 'Solar tenders', steps: [{ n: 1, title: 'Search' }] } }), workState(11, 'running')] },
  progress: { what: 'work an earlier version left running', mark: { testid: 'chat2-prior-work' },
    frames: [...WORK(routing('too_long')), ev(7, 'work.planned', 'q1', { work_item_id: 'w1', steps: [{ n: 1, title: 'Search the tender sites' },
      { n: 2, title: 'Read each tender' }] }), ev(8, 'work.step', 'q1', { work_item_id: 'w1', step: { n: 1, title: 'Search the tender sites', state: 'running' } }),
    workState(9, 'running', { spent_usd: 0.02, spent_basis: 'measured' })] },
  streamingWork: { what: 'the work writing its answer, live', mark: { testid: 'chat2-answer-text' },
    frames: [...WORK(), workWords('q1', 0, 'Three tenders so far: the school roof')] },
  streaming: { what: 'the conversation writing its answer, live (an attempt dropped and written again)', mark: { testid: 'chat2-answer-text' },
    frames: [received(1, 'q1', 'Hello'), words('q1', 0, 'Let me look.', { part: 'ack' }), drop('q1', { part: 'ack' }), words('q1', 0, 'Hello th'), drop('q1'),
      words('q1', 0, 'Hello there, the oven', { attempt: 2 })] },
  actions: { what: 'the actions of one answer share one line in the exchange, in every state a card has', mark: { testid: 'chat2-count' },
    frames: [...talk('q1', 'Send it, and add the tasks', 'Please look at the cards.'),
      ev(20, 'action.opened', 'q1', actionCard('waiting', 0)),
      ...['waiting', 'done', 'rejected', 'failed', 'unsure'].map((state, n) => ev(21 + n, 'action.changed', 'q1', actionCard(state, n + 1)))] },
  doing: { what: 'what runs while no words come yet', mark: { testid: 'chat2-doing' },
    frames: [received(1, 'q1', 'Find a laser cutter'), { type: 'doing', request_id: 'q1', tools: ['web_search', 'read_mail'] }] },
  step: { what: 'the steps of the answer so far (drawn by hud/flow, not in the exchange)', mark: { testid: 'chat2-doing' },
    frames: [received(1, 'q1', 'Find a laser cutter'), { type: 'step', request_id: 'q1', step: { n: 1, kind: 'think', state: 'done', round: 1, at: 0, ms: 900 } },
      { type: 'doing', request_id: 'q1', tools: ['web_search'] }] },
  running: { what: 'a background job that runs: its steps and its Stop are the line between the person and the answer', mark: { testid: 'chat2-job-stop' },
    frames: [...talk('q1', 'Compare the flour prices of our three suppliers and tell me in one line who is the cheapest of them', 'I started. You will find the result here.'),
      ev(20, 'action.changed', 'q1', RUNNING_JOB), ...RUNNING_STEPS('j1')],
    setup: { flows: { j1: { ms: 900, job: { state: 'running', title: 'Compare flour prices' }, steps: [{ n: 1, kind: 'goal', state: 'done', round: 1, at: 0, ms: 900 }] } } } },
  behind: { what: 'an answer still written after the person wrote on: the same line', mark: { testid: 'chat2-answer-flow' },
    frames: [received(1, 'q1', 'Which supplier is cheapest?'), received(2, 'q2', 'What day is it?'), ...RUNNING_STEPS('q1')],
    setup: { flows: { q1: { ms: 900, steps: [{ n: 1, kind: 'think', state: 'done', round: 1, at: 0, ms: 900 }] }, q2: { ms: 900, steps: [{ n: 1, kind: 'think', state: 'done', round: 1, at: 0, ms: 900 }] } } } },
  starting: { what: 'background work being set up: its title, before the work is saved', mark: { testid: 'chat2-starting' },
    frames: [received(1, 'q1', 'Price a wedding cake'), words('q1', 0, 'Setting this up: Wedding cake prices', { part: 'ack' })] },
  queued: { what: 'work an earlier version left waiting for its turn', mark: { testid: 'chat2-prior-work' }, frames: workIn('queued', { kind: 'quick' }) },
  planning: { what: 'work an earlier version left planning', mark: { testid: 'chat2-prior-work' }, frames: workIn('planning', { kind: 'think', executor: 'inline' }) },
  waitingInfo: { what: 'work waiting for the person\'s answer', mark: { testid: 'chat2-request' }, frames: workIn('waiting_info', {}, { waiting_on: 'form' }) },
  paused: { what: 'work paused', mark: { testid: 'chat2-request' }, frames: workIn('paused') },
  workFailed: { what: 'work that failed', mark: { testid: 'chat2-request' }, frames: workIn('failed', {}, { spent_usd: 0.01, spent_basis: 'estimated', reason_code: 'failed' }) },
  stopped: { what: 'work that stopped, with its stopped answer', mark: { testid: 'chat2-stopped' }, frames: [...WORK().slice(0, 4),
    workState(5, 'stopped'), answer(6, 'q1', 'stopped', 'Two tenders were found before the stop.', { written_by: 'work', work_item_id: 'w1' }),
    ev(7, 'request.state', 'q1', { state: 'stopped' })] },
  failedAnswer: { what: 'an answer that says the work failed', mark: { testid: 'chat2-failed-answer' },
    frames: talk('q1', 'Find the offers', 'The search failed.', { kind: 'failed' }) },
  failed: { what: 'a request that failed, in its own plain words, with Retry', mark: { testid: 'chat2-failed' },
    frames: [received(1, 'q1', 'Find the offers'), ev(2, 'request.state', 'q1', { state: 'failed', failure: { plain_key: 'failed' } })] },
  usageUnavailable: { what: 'a request the ledger could not count', mark: { testid: 'chat2-failed' },
    frames: [received(1, 'q1', 'Find the offers'), ev(2, 'request.state', 'q1', { state: 'failed', failure: { code: 'usage_unavailable' } })] },
  undelivered: { what: 'a message not delivered, with Retry and Remove', mark: { testid: 'chat2-undelivered' }, frames: [],
    setup: { outbox: outbox([{ id: 'kept-2', message: 'Refused before the reload', status: 'failed', reason: 'refused' }]) } },
  question: { what: 'a question back: a field of every kind, Send, Just pick', mark: { hud: 'ask-question' },
    frames: [received(1, 'q1', 'Plan our open day'), ev(2, 'request.outcome', 'q1', { outcome: 'ask', basis: 'chat', routing: routing('form') }),
      answer(3, 'q1', 'ask', 'A few details change the plan.', { form: { form_id: 'q1', title: 'The open day', for_tool: null, work_item_id: null, fields: FIELDS } }),
      ev(4, 'request.state', 'q1', { state: 'answered' })] },
  choices: { what: 'choices to tap: confirm a stop', mark: { hud: 'ask-choices' }, frames: [received(1, 'q1', 'Stop it'),
    ev(2, 'request.outcome', 'q1', { outcome: 'ask', routing: routing() }), answer(3, 'q1', 'ask', 'Tap to stop it.', { form: form('q1') })] },
  pickTarget: { what: 'choices to tap: which work to steer, each with its item', mark: { hud: 'ask-choices' }, frames: [received(1, 'q1', 'Change the tender work'),
    ev(2, 'request.outcome', 'q1', { outcome: 'ask', routing: routing() }), answer(3, 'q1', 'ask', 'Which work?', { form: form('q1', 'pick_target', 'steer', {
      fields: [{ key: 'pick', kind: 'choice', required: true, options: ['Solar tenders', 'Not now'] }],
      item_notes: [{ outside: false, title: 'Solar tenders', number: 3, asked: 'Find tenders' }, null] }) })] },
  workLimit: { what: 'choices to tap: the work limit reached', mark: { hud: 'ask-choices' }, frames: [received(1, 'q1', 'Start one more'),
    ev(2, 'request.outcome', 'q1', { outcome: 'ask', routing: routing() }), answer(3, 'q1', 'ask', 'Three works run already.', { form: form('q1', 'work_limit', 'stop') })] },
  tapped: { what: 'a choice tapped: the answer of the tap in its own window', mark: { testid: 'chat2-request' }, frames: [received(1, 'q1', 'Stop it'),
    ev(2, 'request.outcome', 'q1', { outcome: 'ask', routing: routing() }), answer(3, 'q1', 'ask', 'Tap to stop it.', { form: form('q1') }),
    ev(4, 'request.state', 'q1', { state: 'answered' }),
    received(5, 'f1', 'Stop Solar tenders', { origin: 'form', origin_ref: 'q1' }), ev(6, 'form.answered', 'f1', { form_request_id: 'q1', by_request_id: 'f1' }),
    ev(7, 'request.outcome', 'f1', { outcome: 'control', routing: routing() }),
    answer(8, 'f1', 'control', 'Solar tenders ends after this step.', { control: { action: 'stop', work_item_id: 'w1' }, reply_to_seq: 5 }),
    ev(9, 'request.state', 'f1', { state: 'answered' })] },
  repairs: { what: 'two services needed by one reply', mark: { testid: 'chat2-answer-text' },
    frames: talk('q1', 'Find the meeting in my mail and block my calendar.', 'I need access to Gmail and Google Calendar first.', {
      extra: { notes: [{ key: 'chat.action', target: 'connect', ability: 'read_email' },
        { key: 'chat.action', target: 'connect', ability: 'calendar_block' }] } }) },
  opens: { what: 'a window of Kalmex offered by the answer', mark: { testid: 'chat2-open' },
    frames: talk('q1', 'How much did I spend?', 'This chat cost $0.34 so far.', { extra: { notes: [{ key: 'open', place: 'usage' }] } }) },
  reconnect: { what: 'a connection that needs signing in again', mark: { testid: 'chat2-reconnect' },
    frames: talk('q1', 'Any mail?', 'The old line.', { kind: 'cannot', outcome: 'cannot',
      extra: { cannot: { code: 'needs_reconnect' }, notes: [{ key: 'work.connection_notice', notice: { kind: 'needs_reconnect', connection_id: 'm1' } }] } }) },
  scheduled: { what: 'an answer to a scheduled request', mark: { testid: 'chat2-answer-text' },
    frames: talk('q1', 'The Monday sales line', 'Sales were 18 last week.', { got: { origin: 'schedule', origin_ref: 's1' } }) },
  retried: { what: 'an answer to a request sent again', mark: { testid: 'chat2-answer-text' },
    frames: talk('q1', 'Hello', 'Hello there.', { got: { origin: 'retry', origin_ref: 'q0' }, route: { ...LEGACY_ROUTING } }) },
  waiting: { what: 'a request received, the reply not here yet', mark: { testid: 'chat2-request' },
    frames: [received(1, 'q1', 'Hello'), ev(2, 'request.state', 'q1', { state: 'received' })] },
  sending: { what: 'the message on its way', mark: { testid: 'chat2-sending-line' }, frames: [],
    setup: { hang: true, outbox: outbox([{ id: 'kept-1', message: 'Kept before the reload', status: 'waiting' }]) } },
  checking: { what: 'Checking, in the reply slot of a message just sent', mark: { hud: 'reply-slot' }, frames: [],
    setup: { hang: true }, act: { type: 'Is the oven on?' } },
  dropped: { what: 'the model a reply could not use, said under it', mark: { hud: 'reply-dropped' },
    frames: talk('q1', 'Hello', 'Hello there.', { route: routing('conversation_fixed', { dropped: [{ layer: 'chat', model: 'gpt-5', reason: 'no_key' }] }) }) },
  foot: { what: 'the foot\'s Copy and Share', mark: { hud: 'reply-foot' }, frames: talk('q1', 'Hello', 'Hello there.') },
  late: { what: 'the notice of a late result, between windows: it jumps to its own window', mark: { testid: 'chat2-late-notice' }, between: true,
    frames: [...WORK(), received(7, 'n1', 'Something else'), ev(8, 'request.outcome', 'n1', { outcome: 'answer', routing: routing() }),
      answer(9, 'n1', 'answer', 'The other answer.\n'.repeat(65), { reply_to_seq: 7 }), ev(10, 'request.state', 'n1', { state: 'answered' }),
      answer(11, 'q1', 'result', 'Three tenders were found.', { written_by: 'work', work_item_id: 'w1', reply_to_seq: 1 }),
      workState(12, 'done'), ev(13, 'request.state', 'q1', { state: 'done' })] },
}

export const REPORT_TEXT = REPORT

// S28 - CHAT-PANEL-NARROW: what is widest in a window, for the size guard (exchangeBrowser.mjs `sizesHeld`), drawn
// beside every case above at every width where the layout changes: a long question as the title, a table of six
// columns, a long unbroken address in the words. They carry no kind of their own (each kind has its case above).
const LONG_Q = 'Before we decide on the winter opening hours, can you look at how many customers came in before eight on '
  + 'weekdays in the last three months, compare it with last year, and tell me whether opening at seven still pays?'
export const WIDE_CASES = {
  longQuestion: { what: 'a question longer than two lines, as the window\'s title', mark: { testid: 'chat2-answer-text' },
    frames: talk('q1', LONG_Q, 'Opening at seven still pays on Mondays and Fridays.') },
  wideTable: { what: 'a table of six columns in the answer', mark: { hud: 'msg-table' },
    frames: talk('q1', 'Sales by shop?', 'Sales by shop:\n\n| Shop | Mon | Tue | Wed | Thu | Fri |\n|---|---|---|---|---|---|\n'
      + '| Harbour Street bakery | 1,820 | 1,940 | 2,010 | 1,760 | 2,450 |\n| Market Square kiosk | 640 | 710 | 690 | 720 | 980 |') },
  // S28 - CHAT-PANEL-NARROW fix 2 (check 2, M1): tables wider than the panel at every size, whose figures a cut would
  // turn into other figures: an amount at the end of eight columns, dates, a long amount and a long account number
  figuresTable: { what: 'a table of eight columns ending in amounts, with dates', mark: { hud: 'msg-table' },
    frames: talk('q1', 'Sales and totals by shop?', 'By shop:\n\n| Shop | Opened | Mon | Tue | Wed | Thu | Fri | Total |\n'
      + '|---|---|---|---|---|---|---|---|\n| Harbour Street bakery | 14/11/2026 | 1,820 | 1,940 | 2,010 | 1,760 | 2,450 | 1,444,444.43 USD |\n'
      + '| Market Square kiosk | 01/12/2026 | 640 | 710 | 690 | 720 | 980 | 748.80 USD |') },
  accountTable: { what: 'a table of three columns with a long name, a long amount and an account number', mark: { hud: 'msg-table' },
    frames: talk('q1', 'Who do we owe?', 'Open payments:\n\n| Supplier | Amount | Account |\n|---|---|---|\n'
      + '| Northern Flour and Grain Cooperative of the Upper Valley | 1,444,444,444.43 USD | IL620108000000099999999 |') },
  // S28 - CHAT-PANEL-NARROW fix 2 (check 2, L5): a file attached to the next message, its name long and unbroken
  attached: { what: 'a text file with a long name attached to the next message', mark: { testid: 'chat2-answer-text' },
    frames: talk('q1', 'Hello', 'Hello there.'), setup: { kept: { 'pictures:c1': [{ name: 'opening-hours-comparison-weekdays-before-eight-final-version-two.csv',
      key: '2026/winter/opening-hours-comparison-weekdays-before-eight-final-version-two.csv', mime: 'text/csv', size: 9, state: 'ready' }] } } },
  // S28 - CHAT-PANEL-NARROW fix 2: a long draft of several lines being typed, with two files attached (the composer at its
  // tallest; the answer keeps its readable minimum)
  longDraft: { what: 'a draft of eight lines and two files attached', mark: { testid: 'chat2-answer-text' },
    frames: talk('q1', 'Hello', 'Hello there.'), setup: { kept: {
      draft: ['Please compare the opening hours of both shops for the winter weeks,', 'and list the days where the morning shift',
        'starts before eight.', 'Add the staff count per shift,', 'the total hours per week,', 'and a short note on each change.',
        'Use the attached files.', 'Thank you.'].join('\n'),
      'pictures:c1': [{ name: 'opening-hours.csv', key: 'opening-hours.csv', mime: 'text/csv', size: 9, state: 'ready' },
        { name: 'staff-shifts-winter.csv', key: '2026/staff-shifts-winter.csv', mime: 'text/csv', size: 9, state: 'ready' }] } } },
  longWord: { what: 'a long unbroken address in the words', mark: { testid: 'chat2-answer-text' },
    frames: talk('q1', 'Where is the file?', 'It is at https://files.example.com/bakery/reports/2026/winter/opening-hours-'
      + 'comparison-weekdays-before-eight-final-version-two.pdf and the summary is on its first page.') },
}

// S28 - CHAT-PANEL-NARROW fix 2 (check 2, M3): a chat that scrolls, with a report to open, for the test that a layout
// switch keeps what the person is doing (exchangeBrowser.mjs `keptAcrossSwitches`): the report first, then three long
// answers after it, so the transcript is read above its newest line
const after = (frames, by) => frames.map(f => ({ ...f, seq: f.seq + by, data: { ...f.data,
  ...(f.data.request_seq ? { request_seq: f.data.request_seq + by } : {}), ...(f.data.reply_to_seq ? { reply_to_seq: f.data.reply_to_seq + by } : {}) } }))
const LONG_ANSWER = (topic) => Array.from({ length: 6 }, (_, i) => `${topic}, part ${i + 1}: the morning shift baked more than it sold `
  + 'on the quiet days, and the evening count shows the same loaves left on the shelf each week.').join('\n\n')
export const KEEP_CASE = { what: 'a report, then three long answers: a chat read above its newest line', mark: { testid: 'chat2-document' },
  frames: [...DOCUMENT([{ id: 'o1', kind: 'document', title: 'Bakery waste', result_id: 'r1' }]),
    ...after(talk('q2', 'And the bread?', LONG_ANSWER('Bread')), 10), ...after(talk('q3', 'And the cakes?', LONG_ANSWER('Cakes')), 14),
    ...after(talk('q4', 'And the rolls?', LONG_ANSWER('Rolls')), 18)],
  setup: { results: { r1: RESULT } } }
