// The person writes on while the answer above is still written: each message has its own Stop, a press posts its stop
// route once, and nobody stops another person's message. The real screen over a fake stream (deliveryFakes.mjs).
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { byTestId, chatScreen } from './deliveryFakes.mjs'
import { ev, received, routing } from './eventFakes.mjs'

const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen() {
  const s = await chatScreen()
  OPEN.push(s)
  return s
}
const answered = (seq, rid, text) => [
  ev(seq, 'request.outcome', rid, { outcome: 'answer', routing: routing() }),
  ev(seq + 1, 'answer.committed', rid, { kind: 'answer', text, text_chars: text.length, notes: [], links: [], outputs: [],
    option: '', cost_usd: null }),
  ev(seq + 2, 'request.state', rid, { state: 'answered' })]
const TWO = [received(1, 'q1', 'Plan our open day'), received(2, 'q2', 'and how much would it cost?')]
const stops = (s) => s.calls.filter(c => c.path.endsWith('/stop'))
// the count of a test id inside one request's row
const inRow = (s, rid, testid) => byTestId(s.ui, 'chat2-request').filter(n => n.props['data-request-id'] === rid)
  .reduce((a, row) => a + row.findAll(n => typeof n.type === 'string' && n.props['data-testid'] === testid).length, 0)

test('each of two open messages has its Stop; a press posts its own stop route once', async () => {
  const s = await screen()
  await s.push(TWO)
  assert.equal(inRow(s, 'q1', 'chat2-waiting'), 0, 'the reply above is the line in its exchange, without a word')
  assert.equal(inRow(s, 'q1', 'chat2-answer-flow'), 1)
  assert.equal(inRow(s, 'q1', 'chat2-stop'), 1)
  assert.equal(inRow(s, 'q2', 'chat2-stop'), 1)
  await s.click('chat2-stop', 1)
  await s.click('chat2-stop', 1)
  assert.equal(stops(s).length, 1)
  assert.match(stops(s)[0].path, /\/brain\/v2\/chats\/[^/]+\/requests\/q2\/stop$/)
})

test('the stopped message ends with Stopped. and no Stop is left', async () => {
  const s = await screen()
  await s.push(TWO)
  await s.click('chat2-stop', 1)
  await s.push(answered(3, 'q2', 'Stopped.'))
  assert.equal(inRow(s, 'q2', 'chat2-stop'), 0)
})

test('another person\'s message never shows Stop', async () => {
  const s = await screen()
  await s.push([TWO[0], received(2, 'q2', 'and how much would it cost?', { author_id: 'someone-else' })])
  assert.equal(inRow(s, 'q2', 'chat2-stop'), 0)
})
