// S18 - WORK-HANDOFF-S1, the chat screen's part of one work life (codex WORK-HANDOFF-S1.md acceptance 5 and 6; the
// lifecycle attacks L7, L8, L9 and L15 of checks design-work-handoff DESIGN.md Part 6), on the real screen (the chat
// column with its runtime, rendered by the test renderer) fed the stream's durable events.
//
//   case 5  a work result is drawn exactly once: as it arrives, after one, two and three newer exchanges, after a
//           reload (a new screen reading the same stream from the start), on a second device open throughout, and when
//           the stream drops and replays what it sent (L15: nothing drawn twice); plant P6
//   case 6  "Stopped", "Stopping", "Working" and "Waiting for you" are drawn only when the record says so: moving on to
//           another question never draws "Stopped" under running work; the recorded flag and state do
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { byTestId, chatScreen, feed, shown } from './deliveryFakes.mjs'
import { ev, received, routing } from './eventFakes.mjs'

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

// the tender work: asked, handed to work, running
const WORK = [
  received(1, 'q1', 'Find open tenders'),
  ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: routing() }),
  ev(3, 'ack.committed', 'q1', { text: 'Kalmex will look for tenders.' }),
  ev(4, 'work.created', 'q1', { work_item_id: 'w1', kind: 'quick', title: 'Open tenders', executor: 'inline' }),
  ev(5, 'request.state', 'q1', { state: 'working' }),
  ev(6, 'work.state', 'q1', { work_item_id: 'w1', state: 'running', executor: 'inline' }),
]
// one newer exchange (question and its chat answer), starting at seq
const exchange = (seq, id, words) => [received(seq, id, words), ev(seq + 1, 'request.outcome', id, { outcome: 'answer', routing: routing() }),
  answer(seq + 2, id, 'answer', `The answer to ${words}.`, { reply_to_seq: seq }), ev(seq + 3, 'request.state', id, { state: 'answered' })]
const RESULT_AT = (seq) => [answer(seq, 'q1', 'result', RESULT, { written_by: 'work', work_item_id: 'w1', reply_to_seq: 1 }),
  ev(seq + 1, 'work.state', 'q1', { work_item_id: 'w1', state: 'done', executor: 'inline' }),
  ev(seq + 2, 'request.state', 'q1', { state: 'done' })]

const times = (s, text) => shown(s.ui).split(text).length - 1
const resultRows = (s) => byTestId(s.ui, 'chat2-answer-text').filter(n =>
  textIn(n).includes('Three tenders'))
const textIn = (node) => (node === null || node === undefined ? '' : typeof node === 'string' ? node : (node.children || []).map(textIn).join(' '))

for (const newer of [0, 1, 2, 3]) {
  test(`case 5 / L7: a work result is drawn once after ${newer} newer exchange(s), and stays once after a reload and on a second device`, async () => {
    const stream = feed()
    const s = await screen({ stream })
    const other = await screen({ stream })            // a second device open throughout (L9)
    await s.push(WORK)
    let seq = 7
    for (let i = 0; i < newer; i++) { await s.push(exchange(seq, `n${i}`, `question ${i + 1}`)); seq += 4 }
    await s.push(RESULT_AT(seq))
    await other.settle()
    for (const [name, x] of [['this device', s], ['the second device', other]]) {
      assert.equal(times(x, RESULT), 1, `${name}: the result once`)
      assert.equal(resultRows(x).length, 1, `${name}: one answer row holds it`)
    }
    // the stream drops and replays everything it sent (L15): nothing new is drawn
    await s.push([...WORK, ...RESULT_AT(seq)])
    assert.equal(times(s, RESULT), 1, 'a replayed result is not drawn again')
    // a reload: a new screen reads the same stream from its start (L8)
    const reloaded = await screen({ stream })
    assert.equal(times(reloaded, RESULT), 1, 'after a reload: the result once')
    // a later exchange after the result: still once
    await s.push(exchange(seq + 3, 'z1', 'one more question'))
    assert.equal(times(s, RESULT), 1, 'after a later exchange: the result once')
  })
}

test('case 6 / remark 30: moving on to another question never draws Stopped under open work; the record does', async () => {
  const s = await screen()
  await s.push(WORK)
  assert.equal(s.count('chat2-prior-work'), 1, 'work an earlier version left open')
  await s.push(exchange(7, 'n1', 'something else'))
  assert.equal(s.count('chat2-stopped'), 0, 'no Stopped when the person moves on')
  assert.equal(s.count('chat2-prior-work'), 1, 'moving on changes nothing in the work')
  await s.push([answer(12, 'q1', 'stopped', 'Stopped.', { written_by: 'work', work_item_id: 'w1', reply_to_seq: 1 }),
    ev(13, 'work.state', 'q1', { work_item_id: 'w1', state: 'stopped', stopping: true, executor: 'inline' }),
    ev(14, 'request.state', 'q1', { state: 'stopped' })])
  assert.equal(s.count('chat2-stopped'), 1, 'Stopped once the record says stopped')
  assert.equal(s.count('chat2-prior-work'), 0)
})

test('case 5 / L7, owner ruling of 26 Nov: a late result stands under its own question, a notice at the bottom jumps to it', async () => {
  const s = await screen()
  await s.push([...WORK, ...exchange(7, 'n1', 'something else'), ...RESULT_AT(11)])
  const order = byTestId(s.ui, 'chat2-request').map(n => n.props['data-request-id'])
  assert.deepEqual(order, ['q1', 'n1'], 'the requests in their order; the notice is not a request row')
  const q1 = byTestId(s.ui, 'chat2-request')[0]
  assert.equal(q1.findAll(n => n.props && n.props['data-testid'] === 'chat2-answer-text').length, 1, 'the result under its own question')
  assert.ok(textIn(q1).includes('Three tenders'))
  const n1 = byTestId(s.ui, 'chat2-request')[1]
  assert.ok(!textIn(n1).includes('Three tenders'), 'never between a newer question and its answer')
  assert.equal(s.count('chat2-late-notice'), 1, 'one notice at the bottom')
  assert.equal(s.count('chat2-jump'), 1)
  // the person sends something after it: the notice goes, the result stays under its question, once
  await s.push(exchange(14, 'n2', 'and another thing'))
  assert.equal(s.count('chat2-late-notice'), 0)
  assert.equal(times(s, RESULT), 1)
})
