// The chat screen's part of one background job's life, on the real screen (the chat
// column with its runtime, rendered by the test renderer) fed the stream's durable events.
//   case 5  the end of a job is drawn exactly once: as it arrives, after one, two and three newer exchanges, after a
//           reload (a new screen reading the same stream from the start), on a second device open throughout, and when
//           the stream drops and replays what it sent (nothing drawn twice); an answer that comes after newer ones stands
//           under its own question
//   case 6  the words of a job's state are drawn only when the record says so: moving on to another question never draws
//           "Stopped" under a running job; the recorded state does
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

// the job's card as the server says it (backend/services/mind/actions.py card_of), and the message that started it
const card = (seq, state) => ev(seq, 'action.changed', 'q1', { action_id: 'j1', tool: 'start_job', title: 'Work in the background', seen: 's', outside: [],
  always: false, state: 'done', result: null, undo: false, undone: false, by_itself: false, fields: [{ key: 'title', label: 'Title', value: 'Open tenders', choices: null }], job: { state, revision: 1 } })
const JOB = [
  received(1, 'q1', 'Find open tenders'),
  card(2, 'running'),
  ev(3, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
  answer(4, 'q1', 'answer', 'I started. You will find the result here.'),
  ev(5, 'request.state', 'q1', { state: 'answered' }),
]
// one newer exchange (question and its chat answer), starting at seq
const exchange = (seq, id, words) => [received(seq, id, words), ev(seq + 1, 'request.outcome', id, { outcome: 'answer', routing: routing() }),
  answer(seq + 2, id, 'answer', `The answer to ${words}.`, { reply_to_seq: seq }), ev(seq + 3, 'request.state', id, { state: 'answered' })]
// its end is a message of its own, begun by Kalmex (kalmex_mind_job_end)
const END_AT = (seq, state = 'done', text = RESULT) => [card(seq, state), received(seq + 1, 'e1', 'Finished: Open tenders', { origin: 'schedule', origin_ref: 'q1' }),
  ev(seq + 2, 'request.outcome', 'e1', { outcome: 'answer', routing: routing() }),
  answer(seq + 3, 'e1', 'answer', text, { notes: [{ key: 'job.ended', action_id: 'j1', state }], reply_to_seq: seq + 1 }), ev(seq + 4, 'request.state', 'e1', { state: 'answered' })]

const times = (s, text) => shown(s.ui).split(text).length - 1
const resultRows = (s) => byTestId(s.ui, 'chat2-answer-text').filter(n =>
  textIn(n).includes('Three tenders'))
const textIn = (node) => (node === null || node === undefined ? '' : typeof node === 'string' ? node : (node.children || []).map(textIn).join(' '))

for (const newer of [0, 1, 2, 3]) {
  test(`case 5: the end of a job is drawn once after ${newer} newer exchange(s), and stays once after a reload and on a second device`, async () => {
    const stream = feed()
    const s = await screen({ stream })
    const other = await screen({ stream })            // a second device open throughout
    await s.push(JOB)
    let seq = 6
    for (let i = 0; i < newer; i++) { await s.push(exchange(seq, `n${i}`, `question ${i + 1}`)); seq += 4 }
    await s.push(END_AT(seq))
    await other.settle()
    for (const [name, x] of [['this device', s], ['the second device', other]]) {
      assert.equal(times(x, RESULT), 1, `${name}: the result once`)
      assert.equal(resultRows(x).length, 1, `${name}: one answer row holds it`)
    }
    // the stream drops and replays everything it sent: nothing new is drawn
    await s.push([...JOB, ...END_AT(seq)])
    assert.equal(times(s, RESULT), 1, 'a replayed result is not drawn again')
    // a reload: a new screen reads the same stream from its start
    const reloaded = await screen({ stream })
    assert.equal(times(reloaded, RESULT), 1, 'after a reload: the result once')
    // a later exchange after the result: still once
    await s.push(exchange(seq + 5, 'z1', 'one more question'))
    assert.equal(times(s, RESULT), 1, 'after a later exchange: the result once')
  })
}

test('case 6: moving on to another question never draws Stopped under a running job; the record does', async () => {
  const s = await screen()
  await s.push(JOB)
  assert.equal(s.count('chat2-job-stop'), 1, 'the running job has its line and its Stop')
  assert.equal(times(s, 'Stopped'), 0)
  await s.push(exchange(6, 'n1', 'something else'))
  assert.equal(times(s, 'Stopped'), 0, 'no Stopped when the person moves on')
  assert.equal(s.count('chat2-job-stop'), 1, 'moving on changes nothing in the job')
  await s.push(END_AT(10, 'stopped', 'It found two tenders before it ended.'))
  assert.equal(s.count('chat2-job-stop'), 0)
  assert.match(textIn(byTestId(s.ui, 'chat2-count')[0]), /stopped/i, 'its card says so once the record does')
})

test('case 5: an answer that comes late stands under its own question, a notice at the bottom jumps to it', async () => {
  const s = await screen()
  const late = seq => [ev(seq, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }), answer(seq + 1, 'q1', 'answer', RESULT), ev(seq + 2, 'request.state', 'q1', { state: 'answered' })]
  await s.push([received(1, 'q1', 'Find open tenders'), ...exchange(2, 'n1', 'something else'), ...late(6)])
  const order = byTestId(s.ui, 'chat2-request').map(n => n.props['data-request-id'])
  assert.deepEqual(order, ['q1', 'n1'], 'the requests in their order; the notice is not a request row')
  const q1 = byTestId(s.ui, 'chat2-request')[0]
  assert.equal(q1.findAll(n => n.props && n.props['data-testid'] === 'chat2-answer-text').length, 1, 'the answer under its own question')
  assert.ok(textIn(q1).includes('Three tenders'))
  const n1 = byTestId(s.ui, 'chat2-request')[1]
  assert.ok(!textIn(n1).includes('Three tenders'), 'never between a newer question and its answer')
  assert.equal(s.count('chat2-late-notice'), 1, 'one notice at the bottom')
  assert.equal(s.count('chat2-jump'), 1)
  // the person sends something after it: the notice goes, the answer stays under its question, once
  await s.push(exchange(9, 'n2', 'and another thing'))
  assert.equal(s.count('chat2-late-notice'), 0)
  assert.equal(times(s, RESULT), 1)
})
