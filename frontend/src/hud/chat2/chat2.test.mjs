// The new chat's state and stream reader: events in, state out; applying an event twice changes
// nothing; text only at its offset; the one answer only from answer.committed; the reader reconnects from its cursor
// after a drop, after `again`, after a gap and after 45 s without a byte, and every event and character arrives once.
import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { SCREEN_FILES, screenSource } from './screenSource.mjs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { applyEvent, applyText, columnRows, confirmationOf, initialState, reduce } from './requestState.js'
import { BUDGET, createOutbox, followChat } from './requestStream.js'
import { REACH_PATH } from '../../lib/serverReach.js'
import { testClock } from './deliveryFakes.mjs'      // a clock the test moves (the outbox's time is its budget's)
// every event from the one contract-valid fake: it refuses an event the screen would ignore
import { ev } from './eventFakes.mjs'

const HERE = dirname(fileURLToPath(import.meta.url))

test('server pointers keep the latest open confirmation on its own row for its author only', () => {
  const rule = { id: 'q1', seq: 1, kind: 'style_confirm' }
  const forget = { id: 'q3', seq: 5, kind: 'forget_confirm' }
  let state = initialState()
  function reply(seq, id, refs, author = 'p1') {
    state = applyEvent(state, ev(seq, 'request.received', id, { author_id: author, message: 'Question' }))
    state = applyEvent(state, ev(seq + 1, 'answer.committed', id, { kind: 'answer', text: 'Reply',
      reply_to_seq: seq, notes: refs.length ? [{ open_confirmations: refs }] : [] }))
  }
  reply(1, 'q1', [rule])
  let pending = applyEvent(state, ev(3, 'request.received', 'q2', { author_id: 'p1', message: 'Confirm' }))
  assert.equal(confirmationOf(pending, 'q1', 'p1'), null)
  pending = applyEvent(pending, ev(4, 'request.outcome', 'q2', { outcome: 'answer' }))
  assert.equal(confirmationOf(pending, 'q1', 'p1'), null)
  reply(3, 'q2', [rule])
  assert.equal(confirmationOf(state, 'q1', 'p2'), null)
  assert.equal(confirmationOf(state, 'q2', 'p1'), null)
  assert.deepEqual(confirmationOf(state, 'q1', 'p1'), { question: 'q1', kind: rule.kind })
  reply(5, 'q3', [rule, forget])
  reply(7, 'q4', [], 'p2')
  assert.equal(confirmationOf(state, 'q1', 'p1'), null)
  assert.deepEqual(confirmationOf(state, 'q3', 'p1'), { question: 'q3', kind: forget.kind })
  reply(9, 'q5', [rule])
  assert.equal(confirmationOf(state, 'q3', 'p1'), null)
  assert.equal(confirmationOf(state, 'q1', 'p1').kind, rule.kind)
  reply(11, 'q6', [])
  assert.equal(confirmationOf(state, 'q1', 'p1'), null)
})

const STORY = [
  ev(1, 'request.received', 'q1', { message: 'Find the tenders', origin: 'person', request_seq: 1 }),
  ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: { conversation: null } }),
  ev(3, 'ack.committed', 'q1', { text: 'I am on it.', reply_to_seq: 1 }),
  ev(4, 'work.created', 'q1', { work_item_id: 'w1', kind: 'long', title: 'Solar tenders', executor: 'worker' }),
  ev(5, 'request.state', 'q1', { state: 'working' }),
  ev(6, 'request.received', 'q2', { message: 'And the weather?', origin: 'person', request_seq: 2 }),
  ev(7, 'request.outcome', 'q2', { outcome: 'answer' }),
  ev(8, 'answer.committed', 'q2', { kind: 'answer', text: 'Sunny.', outputs: [] }),
  ev(9, 'request.state', 'q2', { state: 'answered' }),
  ev(10, 'output.added', 'q1', { output_id: 'o1', kind: 'document', title: 'Tenders', result_id: 'r1' }),
  ev(11, 'answer.committed', 'q1', { kind: 'result', text: 'Three tenders.', outputs: [{ id: 'o1', kind: 'document', title: 'Tenders', result_id: 'r1' }] }),
  ev(12, 'request.state', 'q1', { state: 'done' }),
]
const fold = (events, state = initialState()) => events.reduce((s, e) => reduce(s, e).state, state)

test('the story is really applied: no event ignored, both requests drawn (a test of ignored events tests nothing)', () => {
  const s = fold(STORY)
  assert.equal(s.ignored, 0)
  assert.equal(s.cursor, 12)
  assert.deepEqual(s.order, ['q1', 'q2'])
  assert.equal(s.requests.q1.ack, 'I am on it.')
  assert.equal(s.work.w1.title, 'Solar tenders')
  assert.equal(columnRows(s).length, 3)
})

test('applying every event twice changes nothing, in any split', () => {
  const once = fold(STORY)
  assert.deepEqual(fold(STORY, once), once)
  for (let cut = 0; cut <= STORY.length; cut += 1) {
    const resumed = fold(STORY.slice(cut), fold(STORY.slice(0, cut + 2 > STORY.length ? STORY.length : cut + 2)))
    assert.deepEqual(resumed, once, `resumed at ${cut}`)
  }
})

test('the answer is drawn only from answer.committed; a late answer stands under its own question, a notice at the bottom jumps to it', () => {
  const s = fold(STORY)
  assert.equal(s.requests.q1.answer.text, 'Three tenders.')
  const rows = columnRows(s)
  assert.deepEqual(rows.map(r => [r.key, !!r.answerHere, !!r.late]), [['q1', true, false], ['q2', true, false], ['q1:late', false, true]])
  assert.equal(rows.filter(r => r.request.id === 'q1' && r.answerHere).length, 1)
  // no other source draws an answer: a receipt or an approval never becomes one
  const more = fold([ev(13, 'receipt.recorded', 'q2', { receipt_id: 'x', kind: 'draft', summary: 'an answer?' })], s)
  assert.equal(more.requests.q2.answer.text, 'Sunny.')
})

test('text is applied only at its offset; a gap asks for a reconnect; committed text replaces it', () => {
  let s = fold(STORY.slice(0, 1))
  let r = applyText(s, { type: 'text', request_id: 'q1', part: 'answer', at: 0, text: 'Hello' })
  s = r.state
  r = applyText(s, { type: 'text', request_id: 'q1', part: 'answer', at: 0, text: 'Hello there' })   // a reconnect: whole
  assert.equal(r.state.live.q1.text, 'Hello there')
  r = applyText(r.state, { type: 'text', request_id: 'q1', part: 'answer', at: 3, text: 'lo there' })   // before: ignored
  assert.equal(r.state.live.q1.text, 'Hello there')
  const gap = applyText(r.state, { type: 'text', request_id: 'q1', part: 'answer', at: 40, text: 'x' })
  assert.equal(gap.gap, true)
  const done = fold([ev(2, 'request.outcome', 'q1', { outcome: 'answer' }), ev(3, 'answer.committed', 'q1', { kind: 'answer', text: 'Hello there.' })], r.state)
  assert.equal(done.live.q1, undefined)
  assert.equal(applyText(done, { type: 'text', request_id: 'q1', part: 'answer', at: 0, text: 'late words' }).state, done)
})

test('after a hand-off the ack is drawn once: late words of the conversation never come back under it', () => {
  // a frame order the server can send: the conversation's words sent again at 0 after the ack
  const ack = 'I will search the tenders now.'
  const feed = [
    ev(1, 'request.received', 'r1', { message: 'Find tenders', request_seq: 1 }),
    { type: 'text', request_id: 'r1', part: 'answer', by: 'conversation', at: 0, text: ack },
    ev(2, 'request.outcome', 'r1', { outcome: 'delegate' }),
    ev(3, 'ack.committed', 'r1', { text: ack }),
    ev(4, 'work.created', 'r1', { work_item_id: 'w1', title: 'Solar tenders' }),
    ev(5, 'request.state', 'r1', { state: 'working' }),
    { type: 'text', request_id: 'r1', part: 'answer', by: 'conversation', at: 0, text: ack },
    { type: 'text', request_id: 'r1', part: 'answer', at: 0, text: ack },           // a frame without its writer
  ]
  let s = initialState()
  for (const f of feed) s = reduce(s, f).state
  const row = columnRows(s)[0]
  assert.equal(row.request.ack, ack)
  assert.equal(row.live, null)
  assert.equal(row.request.answer, undefined)
  // the work's own words are drawn under the ack from their start, and end with its answer
  s = reduce(s, { type: 'text', request_id: 'r1', part: 'answer', by: 'work', at: 0, text: 'Found 3' }).state
  assert.equal(columnRows(s)[0].live.text, 'Found 3')
  s = reduce(s, { type: 'text', request_id: 'r1', part: 'answer', by: 'work', at: 7, text: ' tenders' }).state
  assert.equal(columnRows(s)[0].live.text, 'Found 3 tenders')
  s = reduce(s, ev(6, 'answer.committed', 'r1', { kind: 'result', text: 'Found 3 tenders.', written_by: 'work' })).state
  assert.equal(columnRows(s)[0].live, null)
})

function sseResponse(frames, { hold = false, signal = null } = {}) {
  const body = frames.map(f => `data: ${JSON.stringify(f)}\n\n`).join('')
  const bytes = new TextEncoder().encode(body)
  let sent = false
  return {
    ok: true, status: 200,
    body: { getReader: () => ({ read: () => {
      if (!sent) { sent = true; return Promise.resolve({ value: bytes, done: false }) }
      if (hold) return new Promise((_, reject) => { if (signal) signal.addEventListener('abort', () => reject(new Error('aborted'))) })
      return Promise.resolve({ value: undefined, done: true })
    } }) },
  }
}

test('the reader reconnects from its cursor after a drop, again and a gap; every event once', async () => {
  const asked = []
  let calls = 0
  const backend = {
    request: async (path, init) => {
      asked.push(Number(new URL(path, 'http://x').searchParams.get('after')))
      calls += 1
      if (calls === 1) return sseResponse([{ type: 'ready', after: 12 }, ...STORY.slice(0, 4)])       // then drops
      if (calls === 2) throw new Error('network down')
      if (calls === 3) return sseResponse([{ type: 'ready', after: 12 }, ...STORY.slice(4, 8), { type: 'again', after: 8 }])
      if (calls === 4) return sseResponse([{ type: 'ready', after: 12 }, { type: 'text', request_id: 'q9', part: 'answer', at: 5, text: 'x' }])
      return sseResponse([{ type: 'ready', after: 12 }, ...STORY.slice(8)], { hold: true, signal: init.signal })
    },
  }
  let state = initialState()
  const stop = followChat({ backend, cid: 'c1', getState: () => state, setState: (s) => { state = s }, sleep: () => Promise.resolve(),
    online: () => new Promise(() => {}) })
  for (let i = 0; i < 100 && state.cursor < 12; i += 1) await new Promise(r => setTimeout(r, 5))
  stop()
  assert.deepEqual(asked, [0, 4, 4, 8, 8])
  assert.deepEqual(state, fold(STORY))
})

test('quiet windows renew silently and a sustained outage is announced once after three seconds', async () => {
  const clock = testClock()
  let calls = 0
  let state = initialState()
  const lost = []
  const backend = { request: async (path, { signal }) => {
    calls++
    if (calls <= 5) return sseResponse([{ type: 'ready', after: 0 }, { type: 'again', after: 0 }])
    if (clock.now() < 4000) throw new Error('offline')
    return sseResponse([{ type: 'ready', after: 0 }], { hold: true, signal })
  } }
  let status
  const stop = followChat({ backend, cid: 'c1', getState: () => state, setState: s => { state = s },
    sleep: clock.sleep, online: () => new Promise(() => {}),
    onStatus: s => { status = s; if (s === 'reconnecting') lost.push(clock.now()) } })
  try {
    await clock.pass(2999)
    assert.ok(calls >= 7)
    assert.deepEqual(lost, [])
    await clock.pass(1)
    assert.deepEqual(lost, [3000])
    await clock.pass(5000)
    assert.deepEqual(lost, [3000])
    assert.equal(status, 'live')
  } finally { stop() }
})

test('a brief interruption cancels the pending connection warning', async () => {
  const clock = testClock()
  const statuses = []
  const state = initialState()
  let calls = 0
  const backend = { request: async (path, { signal }) =>
    sseResponse([{ type: 'ready', after: 0 }], { hold: ++calls > 1, signal }) }
  const stop = followChat({ backend, cid: 'c1', getState: () => state, setState: () => {},
    sleep: clock.sleep, online: () => new Promise(() => {}), onStatus: s => statuses.push(s) })
  try {
    await clock.pass(5000)
    assert.equal(calls, 2)
    assert.ok(!statuses.includes('reconnecting'))
  } finally { stop() }
})

test('the stall rule: 45 s without a byte ends the connection and the reader asks again', async () => {
  let calls = 0
  let clock = 0
  const backend = { request: async (path, init) => {
    calls += 1
    return sseResponse([{ type: 'ready', after: 0 }], { hold: true, signal: init.signal })
  } }
  let state = initialState()
  const realTimeout = globalThis.setTimeout
  const stop = followChat({ backend, cid: 'c1', getState: () => state, setState: (s) => { state = s }, sleep: () => Promise.resolve(),
    online: () => new Promise(() => {}), now: () => clock, stallMs: 30 })
  await new Promise(r => realTimeout(r, 20))
  clock = 10000
  await new Promise(r => realTimeout(r, 1200))
  stop()
  assert.ok(calls >= 2, `reconnected after the stall (calls ${calls})`)
})

test('a message sent while the server is gone waits in the outbox, unposted, and is posted with its id when the browser is online', async () => {
  const posted = []
  const clock = testClock()
  let offline = true
  let back
  const backend = { request: async (path, init) => {
    if (offline) throw new TypeError('Failed to fetch')
    const body = JSON.parse(init.body)
    posted.push(body.id)
    return { status: 202, json: async () => ({ request_id: body.id, writer: 'started' }) }
  } }
  const outbox = createOutbox({ storage: null, backend, cid: 'c1', sleep: clock.sleep, now: clock.now, offline: () => offline,
    online: () => new Promise(r => { back = r }) })
  const id = outbox.send('Hello')
  await clock.pass(60000)
  assert.equal(outbox.waiting().length, 1)
  assert.equal(posted.length, 0, 'nothing is posted while the browser says offline')
  offline = false
  back()
  await clock.settle()
  assert.equal(outbox.waiting().length, 0)
  assert.deepEqual(posted, [id])
  outbox.stop()
})

test('the browser says offline and the server answers, as one on this computer does: two messages go out at once and are answered', async () => {
  const posted = []
  const clock = testClock()
  const backend = { request: async (path, init) => {
    if (path === REACH_PATH) return { ok: true, status: 200 }
    const body = JSON.parse(init.body)
    posted.push(body.id)
    return { status: 202, json: async () => ({ request_id: body.id, writer: 'started' }) }
  } }
  const outbox = createOutbox({ storage: null, backend, cid: 'c1', sleep: clock.sleep, now: clock.now, offline: () => true, online: () => new Promise(() => {}) })
  const first = outbox.send('Cedar')
  await clock.settle()
  assert.deepEqual(posted, [first])
  const second = outbox.send('Birch')
  await clock.pass(60000)
  assert.deepEqual(posted, [first, second], 'each once')
  assert.equal(outbox.waiting().length, 0)
  outbox.stop()
})

test('without a server a message waits, is sent once when the server is back though the browser still says offline, and one taken back is never sent', async () => {
  const posted = []
  const clock = testClock()
  let gone = 'refuses'                 // 'refuses': no connection; 'hangs': no answer at all; 'broken': a gateway without its server
  const backend = { request: async (path, init) => {
    if (gone === 'hangs') return new Promise(() => {})
    if (gone === 'broken') return { ok: false, status: 502 }
    if (gone) throw new TypeError('Failed to fetch')
    if (path === REACH_PATH) return { ok: true, status: 200 }
    posted.push(JSON.parse(init.body).id)
    return { status: 202, json: async () => ({ request_id: posted.at(-1), writer: 'started' }) }
  } }
  const outbox = createOutbox({ storage: null, backend, cid: 'c1', sleep: clock.sleep, now: clock.now, offline: () => true, online: () => new Promise(() => {}) })
  const taken = outbox.send('Never mind'), kept = outbox.send('Hello')
  await clock.pass(20000)
  gone = 'hangs'
  await clock.pass(20000)
  gone = 'broken'
  await clock.pass(20000)
  assert.deepEqual(outbox.items().map(i => [i.id, i.status, i.posts, i.message]), [[taken, 'waiting', 0, 'Never mind'], [kept, 'waiting', 0, 'Hello']],
    'both wait with their words, and no try is counted: nothing was sent')
  outbox.discard(taken)
  gone = ''
  await clock.pass(6000)
  assert.deepEqual(posted, [kept])
  await clock.pass(60000)
  assert.deepEqual(posted, [kept], 'once')
  outbox.stop()
})

test('a message with an unknown outcome is posted once, one refused as busy again within its budget; then it is shown failed', async () => {
  // A 503 that does not say the writer never started may hide a paid call, so only the person sends it again;
  // a 429 was refused before the writer. Then the screen shows it failed with Retry and Remove
  for (const [status, allowed] of [[503, 1], [429, 4]]) {
    const clock = testClock()
    let posts = 0
    const changes = []
    const backend = { request: async () => { posts += 1; return { status } } }
    const outbox = createOutbox({ storage: null, backend, cid: 'c1', sleep: clock.sleep, now: clock.now, online: () => new Promise(() => {}),
      onChange: (left, item) => changes.push(item), offline: () => false, budget: { ...BUDGET, posts: 4 } })
    outbox.send('Hello')
    await clock.pass(BUDGET.lifeMs)
    assert.equal(outbox.waiting().length, 0)
    assert.equal(posts, allowed, `status ${status}`)
    assert.ok(changes.some(item => item && item.status === 'failed'), 'the message is shown failed')
    outbox.stop()
  }
  // offline for longer than the budget's time: failed, never posted
  const clock = testClock()
  let posts = 0
  const outbox = createOutbox({ storage: null, backend: { request: async (path) => { if (path === REACH_PATH) throw new TypeError('Failed to fetch'); posts += 1; return { status: 202 } } }, cid: 'c1',
    sleep: clock.sleep, now: clock.now, online: () => new Promise(() => {}), offline: () => true })
  outbox.send('Later')
  await clock.pass(BUDGET.lifeMs)
  assert.equal(posts, 0)
  assert.equal(outbox.items()[0].status, 'failed')
  outbox.stop()
})

test('every word of the new chat comes from the translation file, and only kit parts draw its rows', () => {
  const src = screenSource()
  // the shell's words and the column's own text file once it exists
  const own = join(HERE, 'locales', 'en.json')
  const en = { ...JSON.parse(readFileSync(join(HERE, '..', '..', 'shell', 'i18n', 'locales', 'en.json'), 'utf8')),
    ...(existsSync(own) ? JSON.parse(readFileSync(own, 'utf8')) : {}) }
  for (const [, key] of src.matchAll(/t\('(hud\.chat2\.[\w.]+)'/g)) {
    assert.ok(en[key] || en[`${key}_other`], `missing ${key}`)
  }
  // the rows are kit parts only; the composer and the price dot are the approved design's own
  // elements, copied from the old panel (ChatScreen.jsx) and the cost card (rows/ReplyDot.jsx)
  for (const file of SCREEN_FILES.filter(f => f.startsWith('rows/') && f !== 'rows/ReplyDot.jsx')) {
    assert.doesNotMatch(screenSource(file), /<button|<div[^>]*onClick|<input|<textarea/, file)
  }
  assert.doesNotMatch(src, /applyEvent|fetch\(/)      // the screen draws the stream's state; it never reads cards
  assert.ok(applyEvent)
})

test('two tabs see a second device once across a 40 second interruption', async () => {
  const clock = testClock()
  const tabs = [initialState(), initialState()]
  const follow = index => followChat({
    cid: 'one', getState: () => tabs[index], setState: next => { tabs[index] = next },
    now: clock.now, sleep: clock.sleep, online: () => new Promise(() => {}),
    backend: { request: async (path, { signal }) => {
      const after = Number(new URL(path, 'http://x').searchParams.get('after'))
      if (!index) return sseResponse(STORY, { hold: true, signal })
      if (!after) return sseResponse(STORY.slice(0, 4))
      assert.equal(after, 4)
      if (clock.now() < 40000) throw new Error('offline')
      return sseResponse(STORY.slice(after), { hold: true, signal })
    } },
  })
  const stops = [follow(0), follow(1)]
  try {
    await clock.pass(39999)
    assert.equal(tabs[1].cursor, 4)
    assert.deepEqual(tabs[0], fold(STORY))
    await clock.pass(5001)
    assert.deepEqual(tabs[1], tabs[0])
  } finally {
    stops.forEach(stop => stop())
  }
})

test('a forget that streams in drops the cached requests and reads from zero once; a forget in history drops nothing', async () => {
  const forget = ev(13, 'memory.hidden', null, { code: 'forgotten' })
  const run = async (start, frames, expectAsked) => {
    const asked = []
    const marks = []
    const statuses = []
    const backend = { request: async (path, init) => {
      const after = Number(new URL(path, 'http://x').searchParams.get('after'))
      asked.push(after)
      return asked.length === 1 ? sseResponse(frames(after)) : sseResponse([{ type: 'ready', after: 13 }, ...STORY, forget], { hold: true, signal: init.signal })
    } }
    let state = start
    const stop = followChat({ backend, cid: 'c1', getState: () => state, setState: (x) => { state = x }, sleep: () => Promise.resolve(),
      online: () => new Promise(() => {}), onCurrent: (v) => marks.push(v), onStatus: s => statuses.push(s) })
    for (let i = 0; i < 100 && asked.length < expectAsked; i += 1) await new Promise(r => setTimeout(r, 5))
    await new Promise(r => setTimeout(r, 40))
    stop()
    assert.ok(!statuses.includes('reconnecting'))
    return { asked, marks, state }
  }
  // the screen holds the story, then the forget streams in (after the ready boundary): it reads again from zero, once
  const live = await run(fold(STORY), () => [{ type: 'ready', after: 12 }, forget], 2)
  assert.deepEqual(live.asked, [12, 0])
  assert.deepEqual(live.marks, [false, true])
  assert.equal(live.state.cursor, 13)
  assert.equal(live.state.ignored, 0)
  // a screen that was away holds the story and finds the forget in the replay (older than the boundary, newer than its cursor)
  const away = await run(fold(STORY), () => [{ type: 'ready', after: 13 }, forget], 2)
  assert.deepEqual(away.asked, [12, 0])
  // a screen that holds nothing reads the forget as history: nothing is dropped, nothing is read again
  const fresh = await run(initialState(), () => [{ type: 'ready', after: 13 }, ...STORY, forget, { type: 'again', after: 13 }], 2)
  assert.deepEqual(fresh.asked.slice(0, 2), [0, 13])   // the next ask is from its cursor, never from zero again
  assert.deepEqual(fresh.marks, [])
  assert.equal(fresh.state.cursor, 13)
})
