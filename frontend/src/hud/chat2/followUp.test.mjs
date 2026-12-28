// S18 - FOLLOW-UP-WAITS on the chat screen: a message that waits for the reply above it says so under it, from its own
// lookup slip (lookup.done, item chat.reply), also after a reload; the line goes when its answer comes. The real
// screen over a fake stream (deliveryFakes.mjs).
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { byTestId, chatScreen, shown } from './deliveryFakes.mjs'
import { ev, received, routing } from './eventFakes.mjs'
import { waitsForReplyOf } from './requestState.js'

const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen() {
  const s = await chatScreen()
  OPEN.push(s)
  return s
}
const slip = (seq, rid) => ev(seq, 'lookup.done', rid, { item: 'chat.reply', op: 'wait', asked: {}, recorded: true, figures: {} })
const answered = (seq, rid, text) => [
  ev(seq, 'request.outcome', rid, { outcome: 'answer', routing: routing() }),
  ev(seq + 1, 'answer.committed', rid, { kind: 'answer', text, text_chars: text.length, notes: [], links: [], outputs: [],
    option: '', cost_usd: null }),
  ev(seq + 2, 'request.state', rid, { state: 'answered' })]

test('a message waiting for the reply above says so, then its answer replaces the line', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Plan our open day'), received(2, 'q2', 'and how much would it cost?'), slip(3, 'q2')])
  assert.equal(s.count('chat2-after-reply'), 1)
  assert.ok(shown(s.ui).includes('I will answer this right after the reply above is finished.'))
  await s.push([...answered(4, 'q1', 'Here is the plan.'), ...answered(7, 'q2', 'The costs are the room and the drinks.')])
  assert.equal(s.count('chat2-after-reply'), 0)
})

test('the line is read from the record only: no slip, no line; another lookup, no line', () => {
  assert.equal(waitsForReplyOf({ lookups: [] }), false)
  assert.equal(waitsForReplyOf({ lookups: [{ item: 'costs.charges', op: 'one' }] }), false)
  assert.equal(waitsForReplyOf({ lookups: [{ item: 'chat.reply', op: 'wait' }] }), true)
  assert.equal(waitsForReplyOf({ lookups: [{ item: 'chat.reply', op: 'wait' }], answer: { text: 'x' } }), false)
})

// S18.217: the waiting message can be stopped, and says its one line once
const stops = (s) => s.calls.filter(c => c.path.endsWith('/stop'))
// the count of a test id inside one request's row
const inRow = (s, rid, testid) => byTestId(s.ui, 'chat2-request').filter(n => n.props['data-request-id'] === rid)
  .reduce((a, row) => a + row.findAll(n => typeof n.type === 'string' && n.props['data-testid'] === testid).length, 0)

test('a waiting message shows one line and the Stop; a press posts its own stop route once', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Plan our open day'), received(2, 'q2', 'and how much would it cost?'), slip(3, 'q2')])
  assert.equal(s.count('chat2-after-reply'), 1)
  assert.equal(inRow(s, 'q2', 'chat2-waiting'), 0, 'the line "Waiting for the reply" is not drawn beside the other')
  assert.equal(inRow(s, 'q2', 'chat2-after-reply'), 1)
  assert.equal(inRow(s, 'q1', 'chat2-waiting'), 0, 'the reply above is the line in its exchange, without a word')
  assert.equal(inRow(s, 'q1', 'chat2-answer-flow'), 1)
  assert.equal(inRow(s, 'q1', 'chat2-stop'), 1)
  assert.equal(inRow(s, 'q2', 'chat2-stop'), 1)
  await s.click('chat2-stop', 1)
  await s.click('chat2-stop', 1)
  assert.equal(stops(s).length, 1)
  assert.match(stops(s)[0].path, /\/brain\/v2\/chats\/[^/]+\/requests\/q2\/stop$/)
})

test('a received message has Stop while the follow-up line still requires a slip', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Plan our open day'), received(2, 'q2', 'what is the capital of Norway?')])
  assert.equal(s.count('chat2-after-reply'), 0)
  assert.equal(inRow(s, 'q2', 'chat2-stop'), 1)
})

test('the stopped waiting message ends with Stopped. and no Stop is left', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Plan our open day'), received(2, 'q2', 'and how much would it cost?'), slip(3, 'q2')])
  await s.click('chat2-stop', 1)
  await s.push(answered(4, 'q2', 'Stopped.'))
  assert.equal(s.count('chat2-after-reply'), 0)
  assert.equal(inRow(s, 'q2', 'chat2-stop'), 0)
})

test('another person\'s waiting message never shows Stop', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Plan our open day'), received(2, 'q2', 'and how much would it cost?', { author_id: 'someone-else' }),
    slip(3, 'q2')])
  assert.equal(inRow(s, 'q2', 'chat2-stop'), 0)
})

test('the Checking line that holds the reply slot ends for a message that waits, so its Stop is drawn', async () => {
  const { checkingEndOf } = await import('./requestState.js')
  const { fold } = await import('./deliveryFakes.mjs')
  const state = fold([received(1, 'q1', 'Plan our open day'), received(2, 'q2', 'and how much would it cost?'),
    received(3, 'q3', 'what is 2 plus 2?'), slip(4, 'q2')])
  assert.equal(checkingEndOf(state, 'q2'), 'words')
  assert.equal(checkingEndOf(state, 'q3'), null)
})
