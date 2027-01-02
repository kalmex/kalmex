// One outgoing item, in the real column (react-test-renderer over a fake stream and server, a clock the test
// moves): the acceptance tests of the outbox and a bug found by reading (Retry twice sent two retries).
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { BUDGET } from './requestStream.js'
import { OUTBOX_PREFIX } from '../../lib/keptOutbox.js'
import { byTestId, chatScreen, feed, memoryStorage, reply, shown, testClock } from './deliveryFakes.mjs'
import { ev, received, routing, words } from './eventFakes.mjs'

const KEY = `${OUTBOX_PREFIX}c1`
const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen(options = {}) {
  const s = await chatScreen(options)
  OPEN.push(s)
  return s
}

// ------------------------------------------------------------------ the stream's events

const answer = (seq, rid, kind, text, extra = {}) => ev(seq, 'answer.committed', rid, { kind, text, text_chars: text.length,
  notes: [], links: [], outputs: [], option: '', cost_usd: null, ...extra })
const failedState = (seq, rid) => ev(seq, 'request.state', rid, { state: 'failed', failure: { plain_key: 'failed' } })
const outcomeOf = (seq, rid) => [ev(seq, 'request.outcome', rid, { outcome: 'answer', routing: routing() }), answer(seq + 1, rid, 'answer', 'Done.'),
  ev(seq + 2, 'request.state', rid, { state: 'answered' })]
const WRITING = [received(1, 'q1', 'Write me a story'), words('q1', 0, 'The baker opened before dawn. ')]       // an answer being written: it has the Stop

// ------------------------------------------------------------------ what the person sees

const hostIds = (node) => { const ids = []; for (let n = node.parent; n; n = n.parent) if (typeof n.type === 'string' && n.props['data-testid']) ids.push([n.props['data-testid'], n.props['data-request-id']]); return ids }
/** Where a node is drawn: `outbox`, or `row:<id>`. */
function placeOf(node) {
  const ids = hostIds(node)
  if (ids.some(([id]) => id === 'chat2-outbox')) return 'outbox'
  const row = ids.find(([id]) => id === 'chat2-request')
  return row ? `row:${row[1]}` : 'none'
}
function look(s) {
  const ui = s.ui
  return {
    sending: byTestId(ui, 'chat2-sending').map(placeOf),
    retry: [...byTestId(ui, 'chat2-resend'), ...byTestId(ui, 'chat2-retry')].map(placeOf),
    remove: byTestId(ui, 'chat2-discard').map(placeOf),
    waiting: byTestId(ui, 'chat2-waiting').map(placeOf),
    undelivered: byTestId(ui, 'chat2-undelivered').map(placeOf),
  }
}
async function write(s, value) {
  const { act } = await import('react-test-renderer')
  await act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value } }))
  await s.click('chat2-send')
}
const stored = (storage) => JSON.parse(storage.getItem(KEY) || '[]')

// ------------------------------------------------------------------ One control, one place

test('a failed message draws Retry and Remove once, at its own outbox row; once the stream shows it, once, on its request\'s row', async () => {
  const s = await screen({ onPost: () => 500 })
  await write(s, 'Find the solar tenders')
  await s.pass(BUDGET.lifeMs)
  assert.deepEqual([look(s).retry, look(s).remove], [['outbox'], ['outbox']])
  const id = s.posts()[0].body.id
  await s.push([received(10, id, 'Find the solar tenders')])
  assert.deepEqual([look(s).retry, look(s).remove], [[`row:${id}`], [`row:${id}`]])
  assert.match(shown(s.ui), /No reply came/)
})

// ------------------------------------------------------------------ Reload

const KEPT = (extra) => ({ id: 't1', message: 'Kept words', posts: 1, spentMs: 0, ...extra })
const got = (seq) => received(seq, 't1', 'Kept words')
const RELOADS = [
  ['waiting, not shown', { status: 'waiting' }, [], { sending: ['outbox'], remove: ['outbox'] }, true],
  ['waiting, received', { status: 'waiting' }, [got(10)], { waiting: ['row:t1'], retry: [] }, true],
  ['sent, moved on', { status: 'sent', confirmed: true }, [got(10), ...outcomeOf(11, 't1')], { sending: [], waiting: [], retry: [] }, false],
  ['failed, failed in the stream', { status: 'failed', reason: 'unreachable' }, [got(10), failedState(11, 't1')], { undelivered: [], retry: ['row:t1'] }, false],
  ['sent, not shown (older than the replay)', { status: 'sent', confirmed: true }, [], { sending: ['outbox'] }, true],
  ['failed, not shown', { status: 'failed', reason: 'unreachable' }, [], { undelivered: ['outbox'], retry: ['outbox'], remove: ['outbox'] }, true],
  ['failed, received not moved', { status: 'failed', reason: 'unreachable' }, [got(10)], { undelivered: ['row:t1'], retry: ['row:t1'], remove: ['row:t1'] }, true],
]
for (const [name, kept, frames, want, keeps] of RELOADS) {
  test(`a reload with a stored message ${name}`, async () => {
    const storage = memoryStorage({ [KEY]: JSON.stringify([KEPT(kept)]) })
    const s = await screen({ storage, onPost: () => 'drop' })
    await s.push(frames)
    const l = look(s)
    for (const [k, v] of Object.entries(want)) assert.deepEqual(l[k], v, k)
    assert.equal(stored(storage).some(i => i.id === 't1'), keeps, 'kept in storage')
  })
}

test('the same reload after a replay from 0 (a second reader) draws the same', async () => {
  const storage = memoryStorage({ [KEY]: JSON.stringify([KEPT({ status: 'failed', reason: 'unreachable' })]) })
  const s = await screen({ storage, onPost: () => 'drop' })
  await s.push([got(10)])
  const before = look(s)
  await s.push([got(10)])
  assert.deepEqual(look(s), before, 'a replay changes nothing')
})

// ------------------------------------------------------------------ The answers by reason

test('410 on a message is "Not sent" at once, never posted again', async () => {
  const s = await screen({ onPost: () => reply(410) })
  const [input] = byTestId(s.ui, 'chat2-input')
  await s.settle()
  const { act } = await import('react-test-renderer')
  await act(async () => input.props.onChange({ target: { value: 'Find the solar tenders' } }))
  await s.click('chat2-send')
  assert.match(shown(s.ui), /Not sent/)
  await s.pass(BUDGET.lifeMs)
  assert.equal(s.posts().length, 1)
})

// ------------------------------------------------------------------ The stream's failed line

test('Retry on a failed request pressed twice fast sends one retry', async () => {
  const s = await screen({ onPost: () => 202 })
  await s.push([received(1, 'q1', 'Find tenders'), failedState(2, 'q1')])
  const retry = byTestId(s.ui, 'chat2-retry')[0]
  const { act } = await import('react-test-renderer')
  await act(async () => { retry.props.onClick(); retry.props.onClick(); await s.clock.settle() })
  await s.pass(5000)
  assert.equal(new Set(s.posts('retry').map(p => p.body.id)).size, 1, 'one retry request')
  assert.equal(byTestId(s.ui, 'chat2-retry').length, 0, 'no second Retry while the retry is live')
})

test('Retry of a message that was not sent, pressed twice fast, posts once, the same id', async () => {
  let fail = true
  const s = await screen({ onPost: () => (fail ? 500 : 202) })
  await write(s, 'Find the solar tenders')
  await s.pass(BUDGET.lifeMs)
  const { id } = s.posts()[0].body
  const before = s.posts().length
  fail = false
  const resend = byTestId(s.ui, 'chat2-resend')[0]
  const { act } = await import('react-test-renderer')
  await act(async () => { resend.props.onClick(); resend.props.onClick(); await s.clock.settle() })
  assert.equal(s.posts().length, before + 1)
  assert.equal(s.posts().at(-1).body.id, id)
})

// ------------------------------------------------------------------ Stop in its own lane, stored

test('Stop pressed while a message is held by a 429 with Retry-After 60 posts at once', async () => {
  const s = await screen({ onPost: () => reply(429, 'busy', { retryAfter: 60 }) })
  await s.push(WRITING)
  const { act } = await import('react-test-renderer')
  await act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value: 'And another thing' } }))
  await s.click('chat2-send')
  assert.equal(s.posts().length, 1)
  await s.click('chat2-stop')
  assert.equal(s.stops().length, 1, 'the Stop did not wait behind the message')
  assert.equal(s.stops()[0].at, s.posts()[0].at)
})

test('Stop with its answer lost, then a reload: the Stop stays disabled and the same Stop is posted again until the record holds the stopped answer', async () => {
  const storage = memoryStorage()
  const clock = testClock()
  const stream = feed()
  stream.push([{ type: 'ready', after: 0 }])
  const a = await screen({ storage, clock, stream, onStop: () => 'drop', ready: false })
  await a.push(WRITING)
  await a.click('chat2-stop')
  assert.doesNotMatch(shown(a.ui), /Stopping/)
  assert.equal(byTestId(a.ui, 'chat2-stop')[0].props.disabled, true)
  assert.ok(stored(storage).some(i => i.kind === 'stop' && i.target === 'answer:q1'))
  await a.unmount()
  OPEN.pop()
  const b = await screen({ storage, clock, stream, onStop: () => 'drop', ready: false, calls: a.calls })
  await b.settle()
  assert.doesNotMatch(shown(b.ui), /Stopping/)
  assert.equal(b.count('chat2-stop'), 1)
  assert.equal(byTestId(b.ui, 'chat2-stop')[0].props.disabled, true, 'after the reload: the same Stop, disabled')
  const before = b.stops().length
  await b.pass(20000)
  assert.ok(b.stops().length > before, 'the same Stop is posted again')
  await b.push(outcomeOf(7, 'q1'))
  assert.equal(b.count('chat2-stop'), 0, 'the record holds the answer: no Stop')
  assert.deepEqual(stored(storage), [], 'the answer arrived: settled, gone from storage')
  const after = b.stops().length
  await b.pass(60000)
  assert.equal(b.stops().length, after)
})

test('a Stop that lost the race to the end shows no failure; one that failed while the answer is written says so with Stop', async () => {
  const s = await screen({ onStop: () => reply(409, 'flow_off') })
  await s.push(WRITING)
  await s.click('chat2-stop')
  assert.equal(s.count('chat2-stop-failed'), 1)
  assert.equal(s.count('chat2-stop'), 1, 'Stop again')
  const t = await screen({ onStop: () => reply(409, 'not_now') })
  await t.push(WRITING)
  await t.click('chat2-stop')
  assert.equal(t.count('chat2-stop-failed'), 0, '409 not_now: the answer ended already (already), no failure')
})

// ------------------------------------------------------------------ Items stored by the build before this one

for (const [kind, extra] of [['message', {}], ['retry', { origin: 'retry', originRef: 'q0' }]]) {
  for (const status of ['waiting', 'sent', 'failed']) {
    test(`a ${kind} stored ${status} by the build before this one loads, draws and ends as a ${kind}`, async () => {
      const id = `${kind}-1`
      const storage = memoryStorage({ [KEY]: JSON.stringify([{ id, message: 'Kept words', status, confirmed: status === 'sent',
        reason: status === 'failed' ? 'unreachable' : undefined, posts: 1, ...extra }]) })
      const s = await screen({ storage, onPost: () => 503 })
      await s.push([received(1, 'q1', 'Another message'), ...outcomeOf(2, 'q1')])
      assert.equal(s.posts()[0]?.body, undefined, 'a stored attempt cannot prove that nothing started')
      assert.match(shown(s.ui), status === 'failed' ? /Not sent/ : /Sending/)
      assert.ok(stored(storage).every(i => i.kind === kind), 'stored again with its kind')
      // it ends as its kind: its request moves on in the stream
      const frames = [received(10, id, 'Kept words', kind === 'retry' ? { origin: 'retry', origin_ref: 'q0' } : {}), ...outcomeOf(11, id)]
      await s.push(frames)
      assert.deepEqual(stored(storage), [])
    })
  }
}

// ------------------------------------------------------------------ Two tabs of one chat

test('A\'s message is stored, B opens: B draws it too, and the server gets one id', async () => {
  const storage = memoryStorage()
  const clock = testClock()
  const stream = feed()
  stream.push([{ type: 'ready', after: 0 }])
  const calls = []
  const a = await screen({ storage, clock, stream, calls, ready: false, onPost: () => 'hang' })
  await write(a, 'Find the solar tenders')
  const b = await screen({ storage, clock, stream, calls, ready: false, onPost: () => 'hang' })
  await b.pass(5000)
  assert.deepEqual(look(b).sending, ['outbox'])
  assert.equal(new Set(calls.filter(c => c.path.endsWith('/requests')).map(c => c.body.id)).size, 1)
})

test('A removes a message that was not sent: storage loses it; B\'s copy is ended by the stream', async () => {
  const storage = memoryStorage()
  const clock = testClock()
  const stream = feed()
  stream.push([{ type: 'ready', after: 0 }])
  const calls = []
  const a = await screen({ storage, clock, stream, calls, ready: false, onPost: () => 500, budget: { ...BUDGET, posts: 2 } })
  await write(a, 'Find the solar tenders')
  await a.pass(BUDGET.lifeMs)
  const b = await screen({ storage, clock, stream, calls, ready: false, onPost: () => 500, budget: { ...BUDGET, posts: 2 } })
  await a.click('chat2-discard')
  const { id } = calls.find(c => c.path.endsWith('/requests')).body
  assert.ok(!stored(storage).some(i => i.id === id), 'A removed it: storage lost it')
  await a.push([received(10, id, 'Find the solar tenders'), ...outcomeOf(11, id)])
  assert.deepEqual(look(b), { sending: [], retry: [], remove: [], waiting: [], undelivered: [] })
  assert.deepEqual(stored(storage), [])
})

// ------------------------------------------------------------------ whole scenarios

test('a form.answered naming a request that is written or failed keeps its view, Stop and Retry', async () => {
  const s = await screen()
  await s.push([...WRITING, ev(7, 'form.answered', 'zz', { form_request_id: 'q1', by_request_id: 'zz' })])
  assert.equal(s.count('chat2-stop'), 1)
  const t = await screen()
  await t.push([received(1, 'q1', 'Hi'), failedState(2, 'q1'), ev(3, 'form.answered', 'zz', { form_request_id: 'q1', by_request_id: 'zz' })])
  assert.equal(t.count('chat2-retry'), 1)
})

test('a message behind one held by a 429: both on their way, no post until the first moves; then one post', async () => {
  let busy = true
  const s = await screen({ onPost: () => (busy ? reply(429, 'busy', { retryAfter: 30 }) : 202) })
  await write(s, 'Find the solar tenders')
  await write(s, 'And another thing')
  assert.deepEqual(s.posts().map(p => p.body.message), ['Find the solar tenders'])
  assert.equal(s.count('chat2-sending-line'), 2)
  busy = false
  await s.pass(31000)
  assert.deepEqual(s.posts().map(p => p.body.message), ['Find the solar tenders', 'Find the solar tenders', 'And another thing'])
})

test('a message behind one that fails for good posts after it; each has its own controls', async () => {
  const s = await screen({ onPost: (b) => (b.message === 'And another thing' ? 202 : 422) })
  await write(s, 'Find the solar tenders')
  await write(s, 'And another thing')
  assert.deepEqual(s.posts().map(p => p.body.message), ['Find the solar tenders', 'And another thing'])
  assert.deepEqual(look(s).retry, ['outbox'], 'only the refused one has Retry')
})
