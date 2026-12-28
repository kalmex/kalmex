// S18 - REGISTRY-SLICE-1, the screen's half of cases 3 and 6 (checks/design-registry DESIGN.md Part 4, Slice 1): the
// price mark (`request.charged`, read through the registry's costs.charges) and the slip record (`lookup.done`) reach
// the reply dot from the stream, are in the one contract, and a reload (the same
// events replayed) shows the same. Nothing recorded draws no cost, never $0.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { problems } from './frameContract.mjs'
import { applyEvent, costOf, initialState, lookupsOf } from './requestState.js'
import { lookedUpLine } from './lookedUp.js'

const WORDS = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'))
const t = (key, vars = {}) => {
  const text = Object.hasOwn(WORDS, key) ? WORDS[key] : vars.defaultValue ?? key
  return text.replace(/\{\{(\w+)\}\}/g, (_, k) => String(vars[k] ?? ''))
}

const at = '2026-11-23T10:00:00Z'
const ev = (seq, type, rid, data) => ({ seq, type, request_id: rid, at, data })
const charged = { recorded: true, cost_usd: 0.00399, total_usd: 0.00399, basis: 'measured', open: 0, charges: 2,
  parts: [{ part: 'conversation', cost_usd: 0.00399, open: 0 }],
  models: [{ part: 'conversation', provider: 'anthropic', model: 'claude-sonnet-5-5', cost_usd: 0.00312 },
    { part: 'conversation', provider: 'anthropic', model: 'claude-haiku-5-5', cost_usd: 0.00087 }] }
const looked = { item: 'costs.charges', op: 'one', asked: { of: 'last' }, recorded: true,
  figures: { request: 1, cost_usd: 0.00412, models: ['claude-sonnet-5-5'] } }
const EVENTS = [
  ev(1, 'request.received', 'q1', { message: 'Hello', origin: 'person', origin_ref: null, request_seq: 1 }),
  ev(2, 'request.outcome', 'q1', { outcome: 'answer', basis: null, routing: { reason: 'conversation_fixed' } }),
  ev(3, 'answer.committed', 'q1', { kind: 'answer', text: 'Hello there.', written_by: 'conversation', work_item_id: null,
    form: null, control: null, cannot: null, notes: [], links: [], outputs: [], reply_to_seq: 1 }),
  ev(4, 'request.charged', 'q1', { ...charged, cost_usd: 0.00412, total_usd: 0.00412, charges: 1,
    models: [charged.models[0]] }),
  ev(5, 'request.received', 'q2', { message: 'what did your last reply cost?', origin: 'person', origin_ref: null,
    request_seq: 2 }),
  ev(6, 'lookup.done', 'q2', looked),
  ev(7, 'request.outcome', 'q2', { outcome: 'answer', basis: null, routing: { reason: 'conversation_fixed' } }),
  ev(8, 'answer.committed', 'q2', { kind: 'answer', text: 'Your last reply cost $0.00412.', written_by: 'conversation',
    work_item_id: null, form: null, control: null, cannot: null, notes: [], links: [], outputs: [], reply_to_seq: 2 }),
  ev(9, 'request.charged', 'q2', charged),
]
const reduce = (events) => events.reduce(applyEvent, initialState())

test('both notes are in the one contract, for the sender and the screen', () => {
  for (const e of EVENTS.filter(x => ['lookup.done', 'request.charged'].includes(x.type))) {
    assert.deepEqual(problems(e, 'sender'), [], e.type)
    assert.deepEqual(problems(e, 'receiver'), [], e.type)
  }
})

test('the price mark: the models and the cost of each reply, from the ledger', () => {
  const s = reduce(EVENTS)
  assert.equal(s.ignored, 0)
  assert.deepEqual(costOf(s.requests.q2), { usd: 0.00399, about: false, open: false,
    models: ['claude-sonnet-5-5', 'claude-haiku-5-5'] })
  assert.deepEqual(costOf(s.requests.q1), { usd: 0.00412, about: false, open: false, models: ['claude-sonnet-5-5'] })
})

test('the slip record: "Looked up: Costs > charges, your last reply", and a reload shows the same', () => {
  const s = reduce(EVENTS)
  const lines = lookupsOf(s.requests.q2).map(x => lookedUpLine(t, x))
  assert.deepEqual(lines, ['Looked up: Costs > charges, your last reply'])
  assert.deepEqual(lookupsOf(s.requests.q1), [])
  // a reload replays the same events from 0 (and a second apply of an event changes nothing)
  const again = reduce([...EVENTS, ...EVENTS])
  assert.deepEqual(again.requests, s.requests)
  assert.deepEqual(lookupsOf(again.requests.q2).map(x => lookedUpLine(t, x)), lines)
  assert.deepEqual(lookedUpLine(t, { item: 'costs.charges', asked: { period: 'this_month' } }),
    'Looked up: Costs > charges, this month')
})

test('nothing recorded draws no cost; an open charge says not settled yet; the newest mark stands', () => {
  const none = reduce(EVENTS.filter(e => e.type !== 'request.charged'))
  assert.equal(costOf(none.requests.q2), null, 'no request.charged: no cost line, never $0')
  const open = reduce([...EVENTS.slice(0, 8), ev(9, 'request.charged', 'q2', { ...charged, open: 1 })])
  assert.equal(costOf(open.requests.q2).open, true)
  const late = reduce([...EVENTS.slice(0, 8), ev(9, 'request.charged', 'q2', { ...charged, open: 1 }),
    ev(10, 'request.charged', 'q2', { ...charged, cost_usd: 0.005, total_usd: 0.005 })])
  assert.deepEqual([costOf(late.requests.q2).usd, costOf(late.requests.q2).open], [0.005, false])
  const refused = reduce([...EVENTS.slice(0, 5), ev(6, 'lookup.done', 'q2', { item: 'costs.charges', op: 'group',
    asked: { by: 'colour' }, recorded: false, figures: {}, refused: 'by' })])
  assert.deepEqual(lookupsOf(refused.requests.q2), [], 'a refused slip read nothing: no Looked up line')
})

test('every charge open: the answer is recorded false, the dot says not settled yet, never $0', () => {
  // S18 - REGISTRY-SLICE-1-FIX (M1): the read answers `recorded: false, why: open`; the mark is that answer as it is
  const answer = { recorded: false, why: 'open', open: 1 }
  const e = ev(9, 'request.charged', 'q2', answer)
  assert.deepEqual(problems(e, 'sender'), [])
  assert.deepEqual(problems(e, 'receiver'), [])
  const s = reduce([...EVENTS.slice(0, 8), e])
  assert.equal(s.ignored, 0)
  assert.deepEqual(costOf(s.requests.q2), { usd: null, about: false, open: true, models: [] })
  // the reply's own part all open beside a settled work part: no cost of the reply, not settled yet
  const own = { ...charged, cost_usd: undefined, open: 1, models: [{ part: 'conversation', provider: 'anthropic',
    model: 'claude-sonnet-5-5', open: 1 }, { part: 'work', provider: 'anthropic', model: 'claude-opus-5-5',
    cost_usd: 0.25 }] }
  delete own.cost_usd
  const mixed = reduce([...EVENTS.slice(0, 8), ev(9, 'request.charged', 'q2', own)])
  assert.equal(mixed.ignored, 0)
  // S18 - WORK-HANDOFF-S1-FIX (M1): the mark is the whole request's, so it names the models of every part
  assert.deepEqual(costOf(mixed.requests.q2), { usd: null, about: false, open: true,
    models: ['claude-sonnet-5-5', 'claude-opus-5-5'] })
  // an open answer that is not well formed (no count of what is open) is ignored, never drawn as a cost
  const bad = reduce([...EVENTS.slice(0, 8), ev(9, 'request.charged', 'q2', { recorded: false, why: 'open', open: 0 })])
  assert.equal(bad.ignored, 1)
  assert.equal(costOf(bad.requests.q2), null)
})

test('a malformed note is ignored, never half applied', () => {
  const bad = reduce([...EVENTS.slice(0, 3), ev(4, 'request.charged', 'q1', { cost_usd: -1 })])
  assert.equal(bad.ignored, 1)
  assert.equal(costOf(bad.requests.q1), null)
})

test('S18 - REGISTRY-SLICE-2: a look of work says the item by its number, or the newest one', () => {
  assert.equal(lookedUpLine(t, { item: 'work.items', op: 'one', asked: { of: '3' } }), 'Looked up: Work > work items, item 3')
  assert.equal(lookedUpLine(t, { item: 'work.items', op: 'one', asked: { of: 'last' } }), 'Looked up: Work > work items, the newest one')
  assert.equal(lookedUpLine(t, { item: 'costs.charges', op: 'one', asked: { of: 'last' } }), 'Looked up: Costs > charges, your last reply')
})

test('S18 - FIGURES-PRICE-SOURCE: a look of the price table says "Looked up: Prices > AI models and services"', () => {
  const looked = { item: 'prices.outside', op: 'list', asked: { filter: { what: 'ai_model', class: 'light' } },
    recorded: true, figures: { count: 6, cut: false, rows: 6 } }
  const e = ev(6, 'lookup.done', 'q2', looked)
  assert.deepEqual(problems(e, 'sender'), [])
  assert.deepEqual(problems(e, 'receiver'), [])
  const s = reduce([...EVENTS.slice(0, 5), e])
  assert.deepEqual(lookupsOf(s.requests.q2).map(x => lookedUpLine(t, x)), ['Looked up: Prices > AI models and services'])
})
