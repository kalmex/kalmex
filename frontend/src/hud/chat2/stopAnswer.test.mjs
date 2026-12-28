// S18 - WORK-HANDOFF-S3-FIX on the chat screen: an answer still being written shows the one Stop (as work's); a press
// posts the request's stop route once and draws the Stop disabled while it is on its way; the record's answer (the
// words shown, then "Stopped.") replaces the live words and no Stop is left; after a reload the same one final answer;
// another person's streaming answer, or an answer already committed, never shows Stop. The real screen over a fake
// stream (deliveryFakes.mjs).
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { byTestId, chatScreen, shown } from './deliveryFakes.mjs'
import { ev, received, routing, words } from './eventFakes.mjs'

const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen(options = {}) {
  const s = await chatScreen(options)
  OPEN.push(s)
  return s
}
const SHOWN = 'The baker opened before dawn. The street smelled of bread. '
const STOPPED = SHOWN.trim() + '\n\nStopped.'
const committed = (seq, rid, text) => [
  ev(seq, 'request.outcome', rid, { outcome: 'answer', routing: routing() }),
  ev(seq + 1, 'answer.committed', rid, { kind: 'answer', text, text_chars: text.length, notes: [], links: [], outputs: [],
    option: '', cost_usd: null, reply_to_seq: 1 }),
  ev(seq + 2, 'request.state', rid, { state: 'answered' })]
const stops = (s) => s.calls.filter(c => c.path.endsWith('/stop'))
const answerText = (s) => shown(s.ui)

test('a streaming answer shows Stop; one press posts its stop route once and draws it disabled', async () => {
  const s = await screen({ onStop: () => 'hang' })
  await s.push([received(1, 'q1', 'Write me a long story'), words('q1', 0, SHOWN)])
  assert.equal(s.count('chat2-stop'), 1)
  await s.click('chat2-stop')
  await s.click('chat2-stop')
  assert.equal(stops(s).length, 1)
  assert.match(stops(s)[0].path, /\/brain\/v2\/chats\/[^/]+\/requests\/q1\/stop$/)
  const button = byTestId(s.ui, 'chat2-stop')[0]
  assert.equal(button.props.disabled, true)
})

test('the stopped answer replaces the live words: the words shown, then Stopped., no Stop left', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Write me a long story'), words('q1', 0, SHOWN)])
  await s.click('chat2-stop')
  await s.push(committed(2, 'q1', STOPPED))
  assert.equal(s.count('chat2-stop'), 0)
  const answers = byTestId(s.ui, 'chat2-answer').filter(n => n.props['data-state'] === 'committed')
  assert.equal(answers.length, 1)
  assert.equal(byTestId(s.ui, 'chat2-answer').filter(n => n.props['data-state'] === 'streaming').length, 0)
  assert.ok(answerText(s).includes('Stopped.'))
  await s.push([words('q1', SHOWN.length, 'late words that must never show')])
  assert.ok(!answerText(s).includes('late words'))
})

test('after a reload the same one stopped answer, and no Stop', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Write me a long story'), ...committed(2, 'q1', STOPPED)])
  assert.equal(s.count('chat2-stop'), 0)
  assert.equal(byTestId(s.ui, 'chat2-answer').filter(n => n.props['data-state'] === 'committed').length, 1)
})

test('another person\'s streaming answer never shows Stop', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Write me a long story', { author_id: 'someone-else' }), words('q1', 0, SHOWN)])
  assert.equal(s.count('chat2-stop'), 0)
})

test('an answer still written behind a newer message has one Stop, at the end of its line, and its steps before it', async () => {
  const s = await screen({ onStop: () => 'hang' })
  await s.push([received(1, 'q1', 'Check the prices.'), received(2, 'q2', 'What day is it?'), ...committed(3, 'q2', 'Friday.'),
    { type: 'step', request_id: 'q1', step: { n: 1, kind: 'given', state: 'done', round: 1, at: 0 } },
    { type: 'step', request_id: 'q1', step: { n: 2, kind: 'tool', name: 'web_search', state: 'running', round: 1, at: 1 } }])
  assert.equal(s.count('chat2-stop'), 1)
  assert.equal(s.count('chat2-doing') + s.count('chat2-waiting') + s.count('chat2-reading'), 0, 'no word of its stage')
  assert.deepEqual(byTestId(s.ui, 'chat2-answer-flow')[0].findAll(n => n.type === 'i').map(n => n.props['data-state']), ['done', 'running'])
  await s.click('chat2-stop')
  assert.equal(byTestId(s.ui, 'chat2-stop')[0].props.disabled, true)
  await s.click('chat2-stop')
  assert.deepEqual(stops(s).map(c => c.path), ['/brain/v2/chats/c1/requests/q1/stop'])
  await s.push(committed(6, 'q1', 'Stopped.'))
  assert.equal(s.count('chat2-stop') + s.count('chat2-answer-flow'), 0)
})

test('a job has one Stop, at the end of the line in the exchange that started it, and Go on comes from the stopped record', async () => {
  const s = await screen({ onPost: () => 'hang' })
  const job = state => ({ action_id: 'j1', tool: 'start_job', title: 'Compare prices', fields: [], state: 'done',
    always: false, outside: [], result: null, job: { state } })
  await s.push([received(1, 'q1', 'Compare prices'), ...committed(2, 'q1', 'Started.'),
    ev(5, 'action.changed', 'q1', job('running')),
    { type: 'step', request_id: 'j1', step: { n: 1, kind: 'tool', name: 'web_search', state: 'running', round: 1, at: 0 } }])
  assert.equal(s.count('chat2-job-stop'), 1)
  await s.click('chat2-job-stop')
  assert.equal(byTestId(s.ui, 'chat2-job-stop')[0].props.disabled, true)
  await s.click('chat2-job-stop')
  assert.deepEqual(s.calls.filter(c => c.path.endsWith('/job')).map(c => [c.path, c.body]), [['/brain/v2/actions/j1/job', { do: 'stop' }]])
  await s.push([ev(6, 'action.changed', 'q1', job('stopped'))])
  assert.equal(s.count('chat2-job-stop') + s.count('chat2-job-flow'), 0)
  await s.click('chat2-count')
  assert.equal(s.count('chat2-job-go-on'), 1)
})
