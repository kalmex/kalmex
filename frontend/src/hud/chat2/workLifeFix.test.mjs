// S18 - WORK-HANDOFF-S1-FIX, the chat screen's part (codex WORK-HANDOFF-S1-FIX.md; check CHECK-S1.md H1 and M1), on
// the real screen (the chat column with its runtime, rendered by the test renderer) fed the stream's durable events.
//
//   H1  "Stopping" comes only from the record: a Stop on its way (held, slow, answered before the stream shows the
//       flag, or past the outbox's wait) draws no state word of its own, only its Stop disabled; when the slow stop
//       never reached the record and the work finished, the result stands and "Stopping" or "Stopped" was never drawn;
// the recorded flag draws "Stopping" (plant S1F-P1: a state word from the outbox)
//   M1  the cost shown about a request is the settled ledger total of the whole request (conversation and work): the
//       conversation's part alone is never shown, while the work runs the mark says not settled yet, and once the work
// answered the runtime reads the one read and the mark is the total (plant S1F-P3: a partial cost shown)
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { byTestId, chatScreen, shown } from './deliveryFakes.mjs'
import { ev, received, routing, words } from './eventFakes.mjs'
import { costOf, initialState, applyEvent, needsCharge, withCharge } from './requestState.js'

const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen(options = {}) {
  const s = await chatScreen(options)
  OPEN.push(s)
  return s
}

const RESULT = 'Three tenders are open this week: the port, the school and the bridge.'
const answer = (seq, rid, kind, text, extra = {}) => ev(seq, 'answer.committed', rid, { kind, text, text_chars: text.length,
  notes: [], links: [], outputs: [], option: '', cost_usd: null, ...extra })
const WORK = [
  received(1, 'q1', 'Find open tenders'),
  ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: routing() }),
  ev(3, 'ack.committed', 'q1', { text: 'Kalmex will look for tenders.' }),
  ev(4, 'work.created', 'q1', { work_item_id: 'w1', kind: 'quick', title: 'Open tenders', executor: 'inline' }),
  ev(5, 'request.state', 'q1', { state: 'working' }),
  ev(6, 'work.state', 'q1', { work_item_id: 'w1', state: 'running', executor: 'inline' }),
]
const STOPPING = (seq) => [ev(seq, 'work.state', 'q1', { work_item_id: 'w1', state: 'running', stopping: true, executor: 'inline' })]
const RESULT_AT = (seq, extra = {}) => [answer(seq, 'q1', 'result', RESULT, { written_by: 'work', work_item_id: 'w1',
  reply_to_seq: 1, cost_usd: 0.00196, cost_basis: 'measured', ...extra }),
ev(seq + 1, 'work.state', 'q1', { work_item_id: 'w1', state: 'done', executor: 'inline' }),
ev(seq + 2, 'request.state', 'q1', { state: 'done' })]
const STOPPED_AT = (seq) => [answer(seq, 'q1', 'stopped', 'Stopped.', { written_by: 'work', work_item_id: 'w1', reply_to_seq: 1,
  cost_usd: 0.00196, cost_basis: 'measured' }),
ev(seq + 1, 'work.state', 'q1', { work_item_id: 'w1', state: 'stopped', stopping: true, executor: 'inline' }),
ev(seq + 2, 'request.state', 'q1', { state: 'stopped' })]
// the registry's costs.charges `one` answer: the conversation's part at hand-off time, then the whole request
const SONNET = { part: 'conversation', provider: 'anthropic', model: 'claude-sonnet-5-5', cost_usd: 0.00068 }
const OPUS = { part: 'work', provider: 'anthropic', model: 'claude-opus-5-5', cost_usd: 0.00196 }
const CONVERSATION_ONLY = { recorded: true, cost_usd: 0.00068, total_usd: 0.00068, basis: 'measured', open: 0, charges: 1,
  parts: [{ part: 'conversation', cost_usd: 0.00068, open: 0 }], models: [SONNET] }
const WHOLE = { recorded: true, cost_usd: 0.00068, total_usd: 0.00264, basis: 'measured', open: 0, charges: 3,
  parts: [{ part: 'conversation', cost_usd: 0.00068, open: 0 }, { part: 'work', cost_usd: 0.00196, open: 0 }],
  models: [SONNET, OPUS] }
const ACK_CHARGE = (seq) => [ev(seq, 'request.charged', 'q1', CONVERSATION_ONLY)]

const stopButton = (s) => byTestId(s.ui, 'chat2-stop')[0]
const text = (s) => shown(s.ui)
const textIn = (node) => (node === null || node === undefined ? '' : typeof node === 'string' ? node : (node.children || []).map(textIn).join(' '))

// ------------------------------------------------------------------ H1

test('H1: a slow Stop that never reached the record: the answer finishes and stands whole, Stopped is never drawn', async () => {
  const s = await screen({ onStop: () => 'hang' })
  await s.push([received(1, 'q1', 'Find open tenders'), words('q1', 0, 'Three tenders are open')])
  await s.click('chat2-stop')
  assert.equal(stopButton(s).props.disabled, true, 'the Stop it sent is drawn disabled')
  await s.pass(60000)                                // past every wait of the outbox: still no word of its own
  assert.ok(!text(s).includes('Stopp'))
  await s.push([ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
    answer(3, 'q1', 'answer', RESULT, { written_by: 'conversation', reply_to_seq: 1 }), ev(4, 'request.state', 'q1', { state: 'answered' })])
  assert.ok(!text(s).includes('Stopp'))
  assert.equal(text(s).split(RESULT).length - 1, 1, 'the answer once')
  assert.equal(s.count('chat2-stop'), 0)
})

// ------------------------------------------------------------------ M1

test('M1: the price mark is the ledger total of the whole request, never the conversation part alone', async () => {
  const s = await screen({ onCharge: () => WHOLE })
  await s.push([...WORK, ...ACK_CHARGE(7)])
  assert.ok(!text(s).includes('0.00068'), 'the conversation part alone is never shown')
  assert.equal(s.count('chat2-cost'), 0)
  assert.equal(s.count('chat2-model'), 0)
  await s.click('chat2-why')
  assert.ok(text(s).includes('not settled yet'), 'while the work runs the total is not settled yet')
  assert.equal(s.calls.filter(c => c.path.endsWith('/charge')).length, 0, 'nothing read before the work answered')
  await s.push(RESULT_AT(8))
  const reads = s.calls.filter(c => c.path.endsWith('/charge'))
  assert.deepEqual(reads.map(c => c.path), ['/brain/v2/requests/q1/charge'], 'the one read, once')
  const price = byTestId(s.ui, 'chat2-cost')
  assert.equal(price.length, 1)
  // the app's one cost format (lib/format.js formatCost) shows two figures: $0.00264 is "$0.0026"
  assert.match(textIn(price[0]), /\$0\.0026$/, 'the total: conversation and work')
  assert.ok(!/\$0\.00068|\$0\.002(?!\d)/.test(text(s)), 'no part of it is shown as the cost')
  await s.push([ev(11, 'request.received', 'q2', { message: 'thanks', request_seq: 11 })])
  assert.equal(s.calls.filter(c => c.path.endsWith('/charge')).length, 1, 'read once per request')
})

test('M1: a stopped work shows the total too; an open read says not settled yet, never a figure', async () => {
  const s = await screen({ onCharge: () => WHOLE })
  await s.push([...WORK, ...ACK_CHARGE(7), ...STOPPING(8), ...STOPPED_AT(9)])
  await s.click('chat2-why')
  assert.match(textIn(byTestId(s.ui, 'chat2-cost')[0]), /\$0\.0026$/)
  const open = await screen({ onCharge: () => ({ recorded: false, why: 'open', open: 1 }) })
  await open.push([...WORK, ...ACK_CHARGE(7), ...RESULT_AT(8)])
  await open.click('chat2-why')
  assert.ok(text(open).includes('not settled yet') && !text(open).includes('$'), 'open: no figure')
  const none = await screen({ onCharge: () => ({ recorded: false }) })
  await none.push([...WORK, ...ACK_CHARGE(7), ...RESULT_AT(8)])
  if (none.count('chat2-why')) await none.click('chat2-why')
  assert.equal(none.count('chat2-cost'), 0, 'nothing recorded: no mark, never $0')
})

test('M1: the one cost function (requestState.js costOf) never falls back to a part', () => {
  const fold = (events) => events.reduce(applyEvent, initialState())
  const running = fold([...WORK, ...ACK_CHARGE(7)])
  assert.deepEqual(costOf(running.requests.q1), { usd: null, about: false, open: true, models: ['claude-sonnet-5-5'] })
  const answered = fold([...WORK, ...ACK_CHARGE(7), ...RESULT_AT(8)])
  assert.equal(needsCharge(answered.requests.q1), true)
  assert.equal(costOf(answered.requests.q1).usd, null, "the work answer's own cost is not the request's cost")
  const read = withCharge(answered, 'q1', WHOLE)
  assert.equal(needsCharge(read.requests.q1), false)
  assert.deepEqual(costOf(read.requests.q1), { usd: 0.00264, about: false, open: false,
    models: ['claude-sonnet-5-5', 'claude-opus-5-5'] })
  // a mark the stream writes after the answer covers the whole request as well
  const later = fold([...WORK, ...ACK_CHARGE(7), ...RESULT_AT(8), ev(11, 'request.charged', 'q1', WHOLE)])
  assert.equal(costOf(later.requests.q1).usd, 0.00264)
  // a request with no work: its own mark is its whole cost
  const chat = fold([received(1, 'c1', 'Hi'), ev(2, 'request.outcome', 'c1', { outcome: 'answer', routing: routing() }),
    answer(3, 'c1', 'answer', 'Hello.', { written_by: 'conversation', reply_to_seq: 1 }),
    ev(4, 'request.charged', 'c1', CONVERSATION_ONLY)])
  assert.equal(needsCharge(chat.requests.c1), false)
  assert.equal(costOf(chat.requests.c1).usd, 0.00068)
})

test('a replayed estimate reads the corrected receipt and drops the estimate label', async () => {
  const s = await screen({ onCharge: () => CONVERSATION_ONLY })
  await s.push([received(1, 'c1', 'Hi'), ev(2, 'request.outcome', 'c1', { outcome: 'answer', routing: routing() }),
    answer(3, 'c1', 'answer', 'Hello.', { written_by: 'conversation', reply_to_seq: 1 }),
    ev(4, 'request.charged', 'c1', { ...CONVERSATION_ONLY, basis: 'estimated', total_usd: 0.004 })])
  await s.click('chat2-why')
  const price = byTestId(s.ui, 'chat2-cost')[0]
  assert.equal(price.props['data-basis'], 'measured')
  assert.match(textIn(price), /\$0\.00068$/)
  assert.equal(s.calls.filter(c => c.path.endsWith('/charge')).length, 1)
})
