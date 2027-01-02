// The chat screen's part of Stop and cost, on
// the real screen (the chat column with its runtime, rendered by the test renderer) fed the stream's durable events.
//   A Stop on its way (held, slow, or past the outbox's wait) draws no word of its own, only its Stop disabled; when the slow
//       stop never reached the record and the answer finished, the answer stands and "Stopped" was never drawn
//   The cost shown about a request is the settled ledger total of the whole request: while a charge is open the mark says
//       not settled yet, and the runtime reads the one read once more and the mark is the total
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
// an answer whose price mark was written while a charge was still open, and the registry's costs.charges `one` answer after it
const ASKED = [received(1, 'q1', 'Find open tenders'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
  answer(3, 'q1', 'answer', RESULT), ev(4, 'request.state', 'q1', { state: 'answered' })]
const SONNET = { part: 'conversation', provider: 'anthropic', model: 'claude-sonnet-5-5', cost_usd: 0.00068 }
const OPUS = { part: 'conversation', provider: 'anthropic', model: 'claude-opus-5-5', cost_usd: 0.00196 }
const FIRST_CALL = { recorded: true, cost_usd: 0.00068, total_usd: 0.00068, basis: 'measured', open: 0, charges: 1,
  parts: [{ part: 'conversation', cost_usd: 0.00068, open: 0 }], models: [SONNET] }
const HALF = { ...FIRST_CALL, open: 1, charges: 2 }
const WHOLE = { recorded: true, cost_usd: 0.00264, total_usd: 0.00264, basis: 'measured', open: 0, charges: 2,
  parts: [{ part: 'conversation', cost_usd: 0.00264, open: 0 }], models: [SONNET, OPUS] }
const CHARGE = (data) => [ev(5, 'request.charged', 'q1', data)]

const stopButton = (s) => byTestId(s.ui, 'chat2-stop')[0]
const text = (s) => shown(s.ui)
const textIn = (node) => (node === null || node === undefined ? '' : typeof node === 'string' ? node : (node.children || []).map(textIn).join(' '))

// ------------------------------------------------------------------ a Stop that never reached the record

test('a slow Stop that never reached the record: the answer finishes and stands whole, Stopped is never drawn', async () => {
  const s = await screen({ onStop: () => 'hang' })
  await s.push([received(1, 'q1', 'Find open tenders'), words('q1', 0, 'Three tenders are open')])
  await s.click('chat2-stop')
  assert.equal(stopButton(s).props.disabled, true, 'the Stop it sent is drawn disabled')
  await s.pass(60000)                                // past every wait of the outbox: still no word of its own
  assert.ok(!text(s).includes('Stopp'))
  await s.push([ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
    answer(3, 'q1', 'answer', RESULT), ev(4, 'request.state', 'q1', { state: 'answered' })])
  assert.ok(!text(s).includes('Stopp'))
  assert.equal(text(s).split(RESULT).length - 1, 1, 'the answer once')
  assert.equal(s.count('chat2-stop'), 0)
})

// ------------------------------------------------------------------ the whole cost

test('the price mark is the ledger total of the whole request, never a settled part of it', async () => {
  let settle
  const s = await screen({ onCharge: () => new Promise(resolve => { settle = resolve }) })
  await s.push([...ASKED, ...CHARGE(HALF)])
  await s.click('chat2-why')
  assert.ok(text(s).includes('not settled yet'), 'a charge is open')
  assert.ok(!text(s).includes('0.00068'), 'the settled part alone is never shown')
  const reads = s.calls.filter(c => c.path.endsWith('/charge'))
  assert.deepEqual(reads.map(c => c.path), ['/brain/v2/requests/q1/charge'], 'the one read, once')
  settle(WHOLE)
  await s.settle()
  const price = byTestId(s.ui, 'chat2-cost')
  assert.equal(price.length, 1)
  // the app's one cost format (lib/format.js formatCost) shows two figures: $0.00264 is "$0.0026"
  assert.match(textIn(price[0]), /\$0\.0026$/, 'the total')
  assert.ok(!/\$0\.00068|\$0\.002(?!\d)/.test(text(s)), 'no part of it is shown as the cost')
  await s.push([ev(6, 'request.received', 'q2', { message: 'thanks', request_seq: 6 })])
  assert.equal(s.calls.filter(c => c.path.endsWith('/charge')).length, 1, 'read once per request')
})

test('a stopped answer shows the total too; an open read says not settled yet, never a figure', async () => {
  const stopped = [received(1, 'q1', 'Find open tenders'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
    answer(3, 'q1', 'answer', 'Three tenders are', { notes: [{ key: 'stopped' }] }), ev(4, 'request.state', 'q1', { state: 'answered' })]
  const s = await screen({ onCharge: () => WHOLE })
  await s.push([...stopped, ...CHARGE(HALF)])
  await s.click('chat2-why')
  assert.match(textIn(byTestId(s.ui, 'chat2-cost')[0]), /\$0\.0026$/)
  const open = await screen({ onCharge: () => ({ recorded: false, why: 'open', open: 1 }) })
  await open.push([...ASKED, ...CHARGE(HALF)])
  await open.click('chat2-why')
  assert.ok(text(open).includes('not settled yet') && !text(open).includes('$'), 'open: no figure')
  const none = await screen({ onCharge: () => ({ recorded: false }) })
  await none.push([...ASKED, ...CHARGE(HALF)])
  if (none.count('chat2-why')) await none.click('chat2-why')
  assert.equal(none.count('chat2-cost'), 0, 'nothing recorded: no mark, never $0')
})

test('the one cost function (requestState.js costOf) never falls back to a part', () => {
  const fold = (events) => events.reduce(applyEvent, initialState())
  assert.equal(costOf(fold([...ASKED.slice(0, 1), ...CHARGE(FIRST_CALL)]).requests.q1), null, 'nothing before the answer')
  const half = fold([...ASKED, ...CHARGE(HALF)])
  assert.equal(needsCharge(half.requests.q1), true)
  assert.deepEqual(costOf(half.requests.q1), { usd: null, about: false, open: true, models: ['claude-sonnet-5-5'] })
  const read = withCharge(half, 'q1', WHOLE)
  assert.equal(needsCharge(read.requests.q1), false)
  assert.deepEqual(costOf(read.requests.q1), { usd: 0.00264, about: false, open: false,
    models: ['claude-sonnet-5-5', 'claude-opus-5-5'] })
  // a settled mark of the stream is the whole cost: nothing is read for it
  const settled = fold([...ASKED, ...CHARGE(FIRST_CALL)])
  assert.equal(needsCharge(settled.requests.q1), false)
  assert.equal(costOf(settled.requests.q1).usd, 0.00068)
})

test('a replayed estimate reads the corrected receipt and drops the estimate label', async () => {
  const s = await screen({ onCharge: () => FIRST_CALL })
  await s.push([received(1, 'c1', 'Hi'), ev(2, 'request.outcome', 'c1', { outcome: 'answer', routing: routing() }),
    answer(3, 'c1', 'answer', 'Hello.'),
    ev(4, 'request.charged', 'c1', { ...FIRST_CALL, basis: 'estimated', total_usd: 0.004 })])
  await s.click('chat2-why')
  const price = byTestId(s.ui, 'chat2-cost')[0]
  assert.equal(price.props['data-basis'], 'measured')
  assert.match(textIn(price), /\$0\.00068$/)
  assert.equal(s.calls.filter(c => c.path.endsWith('/charge')).length, 1)
})
