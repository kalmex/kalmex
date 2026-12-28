// B3 fix rounds 4 and 5: the screen's half of docs/evidence/b3/DELIVERY-DESIGN.md, row by row. The client's table
// (POST_ENDS, classify, answerKind) is walked status by status and body by body; the outbox is played through every
// row with a fake server and a clock the test moves; and the chat column is rendered for real (react-test-renderer)
// to show that every row ends with something the person sees and can act on: "Sending" with Remove, "Waiting for the
// reply", "Not sent" or "No reply came" with Retry and Remove, and a line when a Stop could not be saved. Every item
// ends within its budget (round 5): outboxLife.test.mjs walks every sequence of answers. The server's half is
// backend/tests/test_brain_record_fix4.py.
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { BUDGET, POST_ENDS, TAKEOVERS, UNKNOWN_END, WATCH_MS, answerKind, classify, createOutbox, deliver, retryAfterMs }
  from './requestStream.js'
import { OUTBOX_PREFIX } from '../../lib/keptOutbox.js'
import { byTestId, click, ev, feed, fold, loadBackendClient, loadColumn, memoryStorage, pass, received, render, routeAnswer,
  screenBackend, server, settle, shown, testClock, type } from './deliveryFakes.mjs'

const never = () => new Promise(() => {})

// a failed assertion never leaves an outbox or a screen running (the process would not end)
const created = []
afterEach(() => {
  for (const x of created.splice(0)) {
    try { if (x.stop) x.stop(); else x.unmount() } catch { /* already unmounted */ }
  }
})

function box(srv, extra = {}) {
  const clock = testClock()
  const changes = []
  const outbox = createOutbox({ backend: srv, cid: 'c1', sleep: clock.sleep, online: never, offline: () => false, storage: null,
    now: clock.now, onChange: (items, item) => changes.push(item), ...extra })
  created.push(outbox)
  return { outbox, clock, changes }
}

const first = (outbox) => outbox.items()[0]

/** Move the clock wait by wait until `cond()` holds (or nothing waits any more). */
async function until(clock, cond, what) {
  for (let i = 0; i < 1000 && !cond(); i += 1) if (!(await clock.next())) break
  assert.ok(cond(), what)
}

// ------------------------------------------------------------------ the table

const STATUS_ROWS = [
  [202, 'answer'], [200, 'answer'], [204, 'answer'],
  [429, 'busy'],
  [400, 'final'], [401, 'final'], [403, 'final'], [404, 'final'], [409, 'final'], [413, 'final'], [422, 'final'],
  [408, 'again'], [500, 'again'], [502, 'again'], [503, 'again'], [504, 'again'], [520, 'again'], [599, 'again'],
  [null, 'again'], [undefined, 'again'],
  [418, 'again'], [302, 'again'], [0, 'again'], [451, 'again'], [600, 'again'],
]

test('every row of the client table, a status nobody listed included', () => {
  for (const [status, end] of STATUS_ROWS) assert.equal(classify(status), end, `status ${status}`)
  assert.equal(UNKNOWN_END, 'again', 'the default is the safe one: an unknown end is posted again, never final')
  const reached = new Set(STATUS_ROWS.map(([s]) => POST_ENDS.findIndex(([, match]) => match(typeof s === 'number' ? s : null))))
  assert.deepEqual([...reached].sort((a, b) => a - b), [-1, ...POST_ENDS.map((_, i) => i)])
  assert.equal(POST_ENDS.filter(([, , end]) => end === 'final').length, 1, 'final only by an explicit row')
})

test('a 2xx is sent only when its body is the route\'s answer for this message (a wifi sign-in page is not)', () => {
  const me = { id: 'q1' }
  assert.equal(answerKind({ status: 202, body: routeAnswer('q1', 'started') }, me), 'started')
  assert.equal(answerKind({ status: 202, body: routeAnswer('q1', 'alive') }, me), 'alive')
  assert.equal(answerKind({ status: 202, body: routeAnswer('q1', null) }, me), 'ended')
  for (const body of [null, '<html>', [], {}, { request_id: 'q2', writer: 'started' }, { request_id: 'q1' },
    { request_id: 'q1', writer: 'maybe' }]) {
    assert.equal(answerKind({ status: 200, body }, me), 'foreign', JSON.stringify(body))
  }
  assert.equal(answerKind({ status: 200, body: { ok: true } }, { call: true }), 'ended')
  assert.equal(answerKind({ status: 200, body: null }, { call: true }), 'foreign')
  assert.equal(answerKind({ status: 429 }, me), 'busy')
  assert.equal(answerKind({ status: 404 }, me), 'final')
  assert.equal(answerKind({ status: 404 }, { id: 'q1', adopted: true }), 'stranger')
  assert.equal(answerKind({ status: 503 }, me), 'again')
  assert.equal(answerKind({ status: null }, me), 'again')
  assert.equal(retryAfterMs('30'), 30000)
  assert.equal(retryAfterMs(new Date(Date.UTC(2026, 10, 15, 0, 1)).toUTCString(), Date.UTC(2026, 10, 15)), 60000)
  assert.equal(retryAfterMs('soon'), null)
})

// ------------------------------------------------------------------ the outbox, row by row

test('row 1: a sent message is watched until its request moves, then leaves the outbox', async () => {
  const srv = server(() => 202)
  const { outbox, clock } = box(srv)
  const id = outbox.send('What is two plus two?')
  await clock.settle()
  assert.equal(first(outbox).status, 'sent')
  outbox.observe(fold([received(1, id, 'What is two plus two?')]))
  assert.equal(first(outbox).status, 'sent', 'still watched while it waits for its words')
  outbox.observe(fold([received(1, id, 'What is two plus two?'), ev(2, 'request.outcome', id, { outcome: 'answer' }),
    ev(3, 'answer.committed', id, { kind: 'answer', text: 'Four.' })]))
  assert.equal(outbox.items().length, 0)
  assert.equal(srv.posts.length, 1)
})

for (const [row, ends] of [
  ['2 and 3: a network drop before or after the send', ['drop', 'drop']],
  ['4: a read timeout (the post never answers)', ['hang']],
  ['5: gateway 502, 503, 504, 520 and 599', [502, 503, 504, 520, 599]],
  ['6b and 7: a gateway timeout, the database passing fault', [408, 503]],
  ['11: a status nobody listed, and a 200 that is not the route\'s answer', [418, 302, 0, 'html']],
]) {
  test(`row ${row}: only a person can retry an uncertain send`, async () => {
    for (const end of ends) {
      const srv = server(n => n === 1 ? end : 202)
      const { outbox, clock } = box(srv)
      const id = outbox.send('Find the solar tenders')
      await clock.pass(60000)
      assert.equal(first(outbox).status, 'failed')
      assert.equal(srv.posts.length, 1)
      outbox.resend(id)
      await clock.settle()
      assert.equal(first(outbox).status, 'sent')
      assert.deepEqual(srv.posts.map(p => p.body.id), [id, id])
    }
  })
}

test('row 6: a 429 is counted, its Retry-After honoured up to the ceiling, and a 429 storm ends failed', async () => {
  const at = []
  const asked = [30, 3600]
  const srv = server(n => { at.push(clock.now()); return n <= 2 ? { status: 429, retryAfter: asked[n - 1] } : 202 })
  const { outbox, clock } = box(srv)
  outbox.send('Busy chat')
  await until(clock, () => first(outbox).status === 'sent', 'accepted after the chat moved on')
  assert.deepEqual(at, [0, 30000, 30000 + BUDGET.retryAfterMaxMs])
  const storm = server(() => 429)
  const b = box(storm)
  b.outbox.send('Busy for ever')
  await b.clock.pass(BUDGET.lifeMs)
  assert.equal(first(b.outbox).status, 'failed')
  assert.equal(storm.posts.length, BUDGET.posts)
})

for (const status of [400, 401, 403, 404, 409, 413, 422]) {
  test(`rows 8 to 10: ${status} is final at once, shown failed, and Retry posts the same id`, async () => {
    let refuse = true
    const srv = server(() => (refuse ? status : 202))
    const { outbox, clock, changes } = box(srv)
    const id = outbox.send('Hello')
    await clock.settle()
    assert.equal(first(outbox).status, 'failed')
    assert.equal(srv.posts.length, 1)
    assert.equal(first(outbox).reason, 'refused')
    assert.ok(changes.some(i => i && i.status === 'failed'), 'the screen was told')
    refuse = false
    outbox.resend(id)
    await clock.settle()
    assert.equal(first(outbox).status, 'sent')
    assert.deepEqual(srv.posts.map(p => p.body.id), [id, id])
  })
}

test('row 12: the budget: BUDGET.posts explicit rate refusals, then failed; Retry starts a fresh budget', async () => {
  assert.equal(BUDGET.posts, 16)
  const srv = server(() => 429)
  const { outbox, clock } = box(srv)
  const id = outbox.send('Hello')
  await clock.pass(BUDGET.lifeMs)
  assert.equal(srv.posts.length, 16)
  assert.equal(first(outbox).reason, 'unreachable')
  outbox.resend(id)
  assert.equal(first(outbox).posts, 1, 'Retry starts a fresh budget (and posts at once)')
  assert.equal(first(outbox).spentMs, 0)
  assert.equal(first(outbox).reason, undefined)
  await clock.pass(BUDGET.lifeMs)
  assert.equal(srv.posts.length, 32, 'the fresh budget is the whole budget again, no more')
  assert.equal(first(outbox).status, 'failed')
})

test('row 12b: the time budget: an item held for BUDGET.lifeMs is failed, however its posts end', async () => {
  const srv = server(() => 'hang')
  const { outbox, clock } = box(srv)
  outbox.send('Hello')
  await clock.pass(BUDGET.lifeMs + BUDGET.postMs)
  assert.equal(first(outbox).status, 'failed')
  assert.ok(srv.posts.length <= Math.ceil(BUDGET.lifeMs / BUDGET.postMs) + 1)
})

test('row 13: a reload draws what the outbox held and goes on with the budget each item has left', async () => {
  const storage = memoryStorage()
  const first1 = box(server(() => ({ status: 503, body: { detail: 'try_again' } })), { storage, budget: { ...BUDGET, posts: 2 } })
  const a = first1.outbox.send('Sent while the server was down')
  await first1.clock.pass(60000)
  assert.equal(first(first1.outbox).status, 'failed')
  const b = first1.outbox.send('Typed just before the reload')
  await first1.clock.settle()                        // its first post went (and was lost)
  first1.outbox.stop()
  const kept = JSON.parse(storage.getItem(`${OUTBOX_PREFIX}c1`))
  assert.deepEqual(kept.map(i => [i.id, i.status, i.posts]), [[a, 'failed', 2], [b, 'waiting', 1]])
  const up = server(() => 'drop')
  const seen = []
  const second = box(up, { storage, onChange: items => seen.push(items), budget: { ...BUDGET, posts: 2 } })
  assert.deepEqual(seen[0].map(i => [i.id, i.status]), [[a, 'failed'], [b, 'waiting']], 'drawn at once')
  await second.clock.pass(60000)
  assert.deepEqual(up.posts.map(p => p.body.id), [b], 'one post left of its budget; the failed one waits for Retry')
  assert.equal(second.outbox.items().find(i => i.id === b).status, 'failed')
})

test('row 13b (the check\'s Y4): a kept message whose request ended long ago (older than the replay) is removed', async () => {
  const storage = memoryStorage({ [`${OUTBOX_PREFIX}c1`]: JSON.stringify([
    { id: 'old-1', message: 'Asked before the phone took over', status: 'sent', confirmed: true, posts: 1 }]) })
  const srv = server((n, body) => ({ status: 202, body: routeAnswer(body.id, null) }))
  const { outbox, clock } = box(srv, { storage })
  outbox.observe(fold([received(300, 'newer', 'A newer message')].map(f => ({ ...f, seq: 300 }))))
  await clock.pass(60000)
  assert.equal(srv.posts.length, 0)
  await clock.pass(BUDGET.lifeMs)
  assert.equal(first(outbox).reason, 'no_reply')
  outbox.resend('old-1')
  await clock.settle()
  assert.equal(outbox.items().filter(i => i.id === 'old-1').length, 0)
  assert.equal(srv.posts.length, 1)
  assert.ok(!(storage.getItem(`${OUTBOX_PREFIX}c1`) || '').includes('old-1'))
})

test('a decision on a plan that an earlier version kept is dropped, never sent as an empty message', async () => {
  const storage = memoryStorage({ [`${OUTBOX_PREFIX}c1`]: JSON.stringify([
    { id: 'p1', kind: 'plan', message: '', target: 'plan-1', originRef: 'w1', approve: true, status: 'waiting', posts: 0 },
    { id: 'm1', message: 'Still to be sent', status: 'waiting', posts: 0 }]) })
  const srv = server((n, body) => ({ status: 202, body: routeAnswer(body.id) }))
  const { outbox, clock } = box(srv, { storage })
  await clock.pass(5000)
  assert.deepEqual(srv.posts.map(p => p.body.message), ['Still to be sent'])
  assert.equal(outbox.items().some(i => i.id === 'p1'), false)
})

test('row 14: a silent writer is watched without taking it over', async () => {
  assert.equal(WATCH_MS, 15000)
  assert.equal(TAKEOVERS, 2)
  const srv = server(() => 202)
  const { outbox, clock } = box(srv)
  const id = outbox.send('Find the solar tenders')
  await clock.settle()
  outbox.observe(fold([received(1, id, 'Find the solar tenders')]))
  await clock.pass(2 * WATCH_MS)
  assert.equal(first(outbox).takeovers, 0)
  assert.equal(srv.posts.length, 1)
  await clock.pass(BUDGET.lifeMs)
  assert.equal(first(outbox).status, 'failed')
  assert.equal(first(outbox).reason, 'no_reply')
  assert.equal(srv.posts.length, 1)
  assert.ok(srv.posts.every(p => p.body.id === id))
})

test('row 14b: a stream receipt beats a delayed preflight refusal', async () => {
  const srv = server(() => ({ status: 503, body: { detail: 'auth_unavailable' } }))
  const { outbox, clock } = box(srv)
  const id = outbox.send('Hello')
  outbox.observe(fold([received(1, id, 'Hello')]))
  await clock.pass(BUDGET.lifeMs)
  assert.equal(first(outbox).reason, 'no_reply')
  assert.equal(first(outbox).takeovers, 0)
  assert.equal(srv.posts.length, 1)
})

test('row 15: a writer that is alive is not a take-over, and receives no nudges: the item ends within its budget', async () => {
  const srv = server((n, body) => ({ status: 202, body: routeAnswer(body.id, n === 1 ? 'started' : 'alive') }))
  const { outbox, clock } = box(srv)
  const id = outbox.send('Think long about this')
  await clock.settle()
  outbox.observe(fold([received(1, id, 'Think long about this')]))
  await clock.pass(5 * WATCH_MS)
  assert.equal(first(outbox).status, 'sent')
  assert.equal(first(outbox).takeovers, 0)
  assert.equal(srv.posts.length, 1)
  // words: progress, no nudge
  await clock.pass(WATCH_MS - 1)
  outbox.observe(fold([received(1, id, 'Think long about this'), { type: 'text', request_id: id, part: 'answer', at: 0, text: 'Let me' }]))
  await clock.pass(WATCH_MS - 1)
  assert.equal(srv.posts.length, 1)
  await clock.pass(BUDGET.lifeMs)
  assert.equal(first(outbox).status, 'failed')
  assert.ok(srv.posts.length <= BUDGET.posts)
})

test('a request of the chat sent elsewhere is held too; a reader of a shared chat leaves it to its author', async () => {
  const srv = server(() => 403)
  const { outbox, clock } = box(srv)
  const state = fold([received(1, 'q-other', 'Someone else asked')])
  outbox.observe(state)
  assert.equal(first(outbox).adopted, true)
  await clock.pass(WATCH_MS)
  assert.equal(srv.posts.length, 0)
  outbox.observe(state)
  await clock.pass(BUDGET.lifeMs)
  assert.equal(srv.posts.length, 0)
  assert.equal(first(outbox).reason, 'no_reply')
})

test('row 16: Stop and a decision follow the same budget and the same table', async () => {
  const run = async (answer, extra = {}) => {
    const clock = testClock()
    const srv = server(answer)
    const end = deliver({ backend: srv, path: '/brain/v2/actions/a1/job', init: { method: 'POST' }, sleep: clock.sleep, now: clock.now,
      online: never, offline: () => false, ...extra })
    let out = null
    end.then(v => { out = v })
    for (let i = 0; i < 1000 && out === null; i += 1) { if (!(await clock.next())) await clock.settle() }
    await clock.settle()
    return { out, posts: srv.posts.length }
  }
  assert.deepEqual(await run(n => (n < 3 ? 503 : { status: 200, body: { ok: true } })), { out: 'sent', posts: 3 })
  assert.deepEqual(await run(() => 409), { out: 'failed', posts: 1 })
  assert.deepEqual(await run(() => 'drop'), { out: 'failed', posts: BUDGET.posts })
  assert.deepEqual(await run(() => 429), { out: 'failed', posts: BUDGET.posts }, 'a 429 storm ends')
  assert.deepEqual(await run(() => 'html'), { out: 'failed', posts: BUDGET.posts }, 'a sign-in page is not a saved Stop')
  const hung = await run(() => 'hang')
  assert.equal(hung.out, 'failed')
  assert.ok(hung.posts <= BUDGET.posts)
})

test('signing out forgets every kept outbox (they hold the person\'s words), here or in another tab', async () => {
  const { createBackend } = await loadBackendClient()
  const storage = memoryStorage({ [`${OUTBOX_PREFIX}c1`]: '[{"id":"a","message":"private words"}]',
    [`${OUTBOX_PREFIX}c2`]: '[]', 'kalmex.chat.outbox.default': '[{"text":"old chat words"}]', 'kalmex.workspace': 'w1' })
  const saved = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', { value: storage, configurable: true })
  try {
    let tell = null
    createBackend({ auth: { onChange: (fn) => { tell = fn }, accessToken: async () => null }, base: 'https://api.example',
      fetch: async () => ({ status: 200 }) })
    tell({ access_token: 't2' }, 'TOKEN_REFRESHED')
    assert.equal(storage.data.size, 4, 'a refreshed token forgets nothing')
    tell(null, 'SIGNED_OUT')
    assert.deepEqual([...storage.data.keys()], ['kalmex.workspace'])
  } finally {
    if (saved) Object.defineProperty(globalThis, 'localStorage', saved)
    else delete globalThis.localStorage
  }
})

// ------------------------------------------------------------------ the screen

function screenDelivery(extra = {}) {
  const clock = testClock()
  return { clock, delivery: { sleep: clock.sleep, now: clock.now, online: never, offline: () => false, storage: null, ...extra } }
}

async function screen(post, extra = {}, storage = null) {
  const { clock, delivery } = screenDelivery({ storage, ...extra })
  const parts = screenBackend({ post, ...(extra.stop ? { stop: extra.stop } : {}) })
  const ui = await render(await loadColumn(storage), parts.backend, delivery)
  created.push(ui)
  await settle(clock)
  return { ui, clock, ...parts }
}

test('screen, rows 8 and 10: a refused message is drawn "Not sent" with Retry and Remove, never vanishes', async () => {
  let refuse = true
  const { ui, clock, posts, stream } = await screen(() => (refuse ? 422 : 202))
  await type(ui, 'Find the solar tenders', clock)
  const [row] = byTestId(ui, 'chat2-outbox')
  assert.ok(row, 'the message is on the screen')
  assert.equal(row.props['data-state'], 'not_sent')
  assert.match(shown(ui), /Find the solar tenders/)
  assert.match(shown(ui), /Not sent\. Your message is kept here\./)
  assert.equal(byTestId(ui, 'chat2-discard').length, 1)
  refuse = false
  await click(ui, 'chat2-resend', clock)
  const id = posts[0].body.id
  assert.deepEqual(posts.map(p => p.body.id), [id, id], 'Retry posts the same id')
  await settle(clock)
  await import('react-test-renderer').then(({ act }) => act(async () => stream.push([received(1, id, 'Find the solar tenders')])))
  await settle(clock)
  assert.equal(byTestId(ui, 'chat2-outbox').length, 0)
  assert.equal(byTestId(ui, 'chat2-request')[0].props['data-request-id'], id)
  assert.match(shown(ui), /Waiting for the reply/)
})

test('screen: a message still sending can be removed once Checking shows, and is then never posted again', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { ui, clock, posts } = await screen(() => ({ status: 503, body: { detail: 'auth_unavailable' } }))
  await type(ui, 'Hello', clock)
  // chat screen slice 1, the owner's Checking ruling: a message of this composer draws neither "Sending" nor
  // "Waiting for the reply"; after 1,200 ms (the Checking line's own timer) Checking shows, with Remove
  assert.doesNotMatch(shown(ui), /Sending/)
  assert.equal(byTestId(ui, 'chat2-discard').length, 0)
  const { act } = await import('react-test-renderer')
  await act(async () => { t.mock.timers.tick(1199) })
  assert.doesNotMatch(shown(ui), /Checking/)
  await act(async () => { t.mock.timers.tick(1) })
  assert.match(shown(ui), /Checking/)
  await click(ui, 'chat2-discard', clock)
  assert.doesNotMatch(shown(ui), /Hello/)
  const before = posts.length
  await pass(clock, BUDGET.lifeMs)
  assert.equal(posts.length, before)
})

test('screen, row 12: the budget spent is drawn "Not sent" with Retry and Remove', async () => {
  const { ui, clock, posts } = await screen(() => ({ status: 503, body: { detail: 'try_again' } }), { budget: { ...BUDGET, posts: 3 } })
  await type(ui, 'Hello', clock)
  await pass(clock, 60000)
  assert.equal(posts.length, 2)
  assert.equal(byTestId(ui, 'chat2-undelivered')[0].props['data-reason'], 'unreachable')
  assert.match(shown(ui), /Not sent/)
  assert.equal(byTestId(ui, 'chat2-resend').length, 1)
  assert.equal(byTestId(ui, 'chat2-discard').length, 1)
})

test('screen, rows 3, 5 and 12: a stored message whose replies were lost shows "No reply came" with Retry and Remove', async () => {
  let up = false
  const { ui, clock, posts, stream } = await screen(() => (up ? 202 : 504), { budget: { ...BUDGET, posts: 3 } })
  await type(ui, 'Find the solar tenders', clock)
  const id = posts[0].body.id
  const { act } = await import('react-test-renderer')
  await act(async () => stream.push([received(1, id, 'Find the solar tenders')]))     // it was stored
  await pass(clock, 60000)
  assert.equal(byTestId(ui, 'chat2-request').length, 1)
  assert.equal(byTestId(ui, 'chat2-undelivered')[0].props['data-reason'], 'unreachable')
  assert.match(shown(ui), /No reply came\. Your message is saved\./)
  assert.equal(byTestId(ui, 'chat2-discard').length, 1)
  up = true
  await click(ui, 'chat2-resend', clock)
  assert.equal(posts.at(-1).body.id, id, 'Retry posts the same id: its replay takes the request over')
  assert.match(shown(ui), /Waiting for the reply/)
})

test('screen, row 13: after a reload the kept messages are drawn and delivered', async () => {
  const storage = memoryStorage({ [`${OUTBOX_PREFIX}c1`]: JSON.stringify([
    { id: 'kept-1', message: 'Kept before the reload', status: 'waiting' },
    { id: 'kept-2', message: 'Refused before the reload', status: 'failed', reason: 'refused' }]) })
  const { ui, clock, posts } = await screen(() => 202, {}, storage)
  assert.match(shown(ui), /Kept before the reload/)
  assert.match(shown(ui), /Refused before the reload/)
  assert.deepEqual(posts.map(p => p.body.id), ['kept-1'])
  assert.equal(byTestId(ui, 'chat2-undelivered').length, 1)
  await click(ui, 'chat2-discard', clock, byTestId(ui, 'chat2-discard').length - 1)
  assert.doesNotMatch(shown(ui), /Refused before the reload/)
})

test('screen, row 13b (the check\'s Y4): after a reload, a kept message older than the replay window ends', async () => {
  // the person sent it, closed the tab while it waited, went on in the same chat on the phone, came back: the stream
  // replays only the newest events, so it never shows this request again
  const kept = () => memoryStorage({ [`${OUTBOX_PREFIX}c1`]: JSON.stringify([
    { id: 'old-1', message: 'Asked before the phone took over', status: 'sent', confirmed: true, posts: 1, spentMs: 4000 }]) })
  // the request ended: the route says writer null
  const ended = kept()
  const a = await screen((n, body) => ({ status: 202, body: routeAnswer(body.id, null) }), {}, ended)
  await pass(a.clock, BUDGET.lifeMs)
  assert.equal(a.posts.length, 0)
  await click(a.ui, 'chat2-resend', a.clock)
  assert.doesNotMatch(shown(a.ui), /Asked before the phone took over/)
  assert.equal(a.posts.length, 1)
  assert.equal(ended.getItem(`${OUTBOX_PREFIX}c1`), null, 'nothing kept')
  // a writer says alive for ever: the budget ends it, drawn with Retry and Remove; Remove forgets it
  const alive = kept()
  const b = await screen((n, body) => ({ status: 202, body: routeAnswer(body.id, 'alive') }), {}, alive)
  await pass(b.clock, BUDGET.lifeMs)
  assert.ok(b.posts.length <= BUDGET.posts - 1, `${b.posts.length} posts`)
  assert.match(shown(b.ui), /No reply came/)
  assert.equal(byTestId(b.ui, 'chat2-resend').length, 1)
  await click(b.ui, 'chat2-discard', b.clock)
  assert.doesNotMatch(shown(b.ui), /Asked before the phone took over/)
  assert.equal(alive.getItem(`${OUTBOX_PREFIX}c1`), null)
  const before = b.posts.length
  await pass(b.clock, BUDGET.lifeMs)
  assert.equal(b.posts.length, before)
})

test('screen, row 14: a request with no words is drawn waiting, and after dead writers failed with Retry', async () => {
  const { ui, clock, posts, stream } = await screen(() => 202)
  const { act } = await import('react-test-renderer')
  await act(async () => stream.push([received(1, 'q1', 'Sent from my phone')]))
  await settle(clock)
  assert.match(shown(ui), /Waiting for the reply/)
  await pass(clock, BUDGET.lifeMs)
  assert.equal(posts.length, 0, 'the other device owns this request')
  assert.match(shown(ui), /No reply came/)
  assert.equal(byTestId(ui, 'chat2-undelivered')[0].props['data-reason'], 'no_reply')
  await click(ui, 'chat2-discard', clock)
  assert.doesNotMatch(shown(ui), /No reply came|Waiting for the reply/, 'removed: the message stays, no mark')
  assert.match(shown(ui), /Sent from my phone/)
})

test('screen, two tabs of one chat (the check\'s Y5): both hold the request, every writer dies, both end within budget', async () => {
  // one server for both tabs: the first post stores the request; a replay within 3 s of a take-over is 503, else the
  // replay takes over and starts a writer, which dies at once
  const storage = memoryStorage()
  const stream = feed()
  stream.push([{ type: 'ready', after: 0 }])
  const shared = []
  let takenAt = -Infinity
  const clock = testClock()
  const post = (n, body) => {
    if (n === 1) { takenAt = clock.now(); return 202 }
    if (clock.now() - takenAt < 3000) return 503
    takenAt = clock.now()
    return { status: 202, body: routeAnswer(body.id, 'started') }
  }
  const delivery = { sleep: clock.sleep, now: clock.now, online: never, offline: () => false, storage }
  const one = screenBackend({ post, stream, shared })
  const two = screenBackend({ post, stream, shared })
  const ui1 = await render(await loadColumn(storage), one.backend, delivery)
  created.push(ui1)
  await settle(clock)
  await type(ui1, 'Find the solar tenders', clock)
  const id = shared[0].body.id
  const { act } = await import('react-test-renderer')
  await act(async () => stream.push([received(1, id, 'Find the solar tenders')]))
  const ui2 = await render(await loadColumn(storage), two.backend, delivery)
  created.push(ui2)
  await settle(clock)
  await pass(clock, BUDGET.lifeMs)
  const posts = shared.filter(p => p.path.includes('/requests'))
  assert.ok(posts.length <= 2 * BUDGET.posts, `${posts.length} posts`)
  assert.equal(posts.length, 1)
  for (const ui of [ui1, ui2]) {
    assert.match(shown(ui), /No reply came/)
    assert.equal(byTestId(ui, 'chat2-resend').length, 1)
    assert.equal(byTestId(ui, 'chat2-discard').length, 1)
  }
  // the answer comes after all (a Retry's writer): both tabs drop it, nothing is kept
  await act(async () => stream.push([ev(2, 'request.outcome', id, { outcome: 'answer' }), ev(3, 'answer.committed', id, { kind: 'answer', text: 'Here.' })]))
  await settle(clock)
  for (const ui of [ui1, ui2]) assert.doesNotMatch(shown(ui), /No reply came|Waiting for the reply/)
  assert.equal(storage.getItem(`${OUTBOX_PREFIX}c1`), null)
  const after = shared.length
  await pass(clock, BUDGET.lifeMs)
  assert.equal(shared.length, after, 'an answered request is never posted again')
})

test('an unfinished plan from an earlier release has no live controls', async () => {
  const { ui, clock, stream } = await screen(() => 202, { stop: () => 409 })
  const { act } = await import('react-test-renderer')
  await act(async () => stream.push([received(1, 'q1', 'Find the tenders'), ev(2, 'request.outcome', 'q1', { outcome: 'delegate' }),
    ev(3, 'ack.committed', 'q1', { text: 'On it.' }), ev(4, 'work.created', 'q1', { work_item_id: 'w1', title: 'Solar tenders' }),
    ev(5, 'request.state', 'q1', { state: 'working' })]))
  await settle(clock)
  assert.equal(byTestId(ui, 'chat2-stop').length, 0)
  assert.match(shown(ui), /earlier version/)
  await act(async () => ui.unmount())
})

for (const detail of ['auth_unavailable', 'try_again']) {
  for (const outage of [30000, 300000]) test('one safe resend after ' + detail + ' outage ' + outage, async () => {
    const srv = server(() => clock.now() < outage ? { status: 503, body: { detail } } : 202)
    const { clock, outbox } = box(srv)
    outbox.send('What waits?', { id: 'one' })
    await clock.pass(301000)
    assert.deepEqual(srv.posts.map(p => p.body.id), ['one', 'one'])
    assert.equal(first(outbox).status, outage === 30000 ? 'sent' : 'failed')
  })
}
// S18.354: the database kept the message, the server gave up on it: the stream shows it and nobody writes its answer
for (const order of ['shown before the refusal', 'shown after the refusal']) {
  test('a kept message whose sending was refused is sent again at once: ' + order, async () => {
    const srv = server(() => (srv.posts.length > 1 ? 202 : { status: 503, body: { detail: 'try_again' } }))
    const { clock, outbox } = box(srv)
    outbox.send('What waits?', { id: 'one' })
    if (order === 'shown before the refusal') outbox.observe(fold([received(1, 'one', 'What waits?')]))
    await clock.pass(250)
    if (order === 'shown after the refusal') outbox.observe(fold([received(1, 'one', 'What waits?')]))
    await clock.pass(3000)
    assert.deepEqual(srv.posts.map(p => p.body.id), ['one', 'one'])
    assert.equal(first(outbox).status, 'sent')
    await clock.pass(60000)
    assert.equal(srv.posts.length, 2)
  })
}
test('a kept message refused twice ends with Retry, never a third sending by itself', async () => {
  const srv = server(() => ({ status: 503, body: { detail: 'try_again' } }))
  const { clock, outbox } = box(srv)
  outbox.send('What waits?', { id: 'one' })
  outbox.observe(fold([received(1, 'one', 'What waits?')]))
  await clock.pass(60000)
  assert.equal(srv.posts.length, 2)
  assert.equal(first(outbox).status, 'failed')
  assert.equal(first(outbox).reason, 'no_reply')
})

test('no automatic send after the paid call started or the result became uncertain', async () => {
  for (const response of [202, 'drop', 502, 'hang', 'html']) {
    const srv = server(() => response)
    const { clock, outbox } = box(srv)
    outbox.send('What waits?', { id: 'one' })
    await clock.pass(90000)
    assert.equal(srv.posts.length, 1, String(response))
  }
})
test('stop or remove cancels a scheduled safe resend', async () => {
  const srv = server(() => ({ status: 503, body: { detail: 'try_again' } }))
  const { clock, outbox } = box(srv)
  outbox.send('What waits?', { id: 'one' })
  await clock.pass(250)
  outbox.send('', { id: 'stop:answer:one', kind: 'stop', target: 'answer:one' })
  await clock.pass(31000)
  assert.equal(srv.posts.filter(p => p.path.endsWith('/requests')).length, 1)
})

test('reload during a post waits for the receipt without sending again', async () => {
  const storage = memoryStorage({ [`${OUTBOX_PREFIX}c1`]: JSON.stringify([
    { id: 'one', message: 'Where?', status: 'waiting', posts: 1 }]) })
  const srv = server(() => 202)
  const { clock, outbox } = box(srv, { storage })
  await clock.pass(1000)
  assert.equal(first(outbox).status, 'waiting')
  outbox.observe(fold([received(1, 'one', 'Where?')]))
  await clock.pass(60000)
  assert.equal(first(outbox).status, 'sent')
  assert.equal(srv.posts.length, 0)
})
