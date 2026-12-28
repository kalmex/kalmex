// B3 fix round 5: the outbox loop is bounded, proved by walking it, not by examples (docs/evidence/b3/DELIVERY-DESIGN.md,
// "The life of an outbox item").
//
// 1. The table LIFE is complete: every state answers every event (a row or, on purpose, nothing), every held state
//    has an exit to removed and to failed, failed has Retry and Remove, removed has no way out.
// 2. The walk: the real outbox (createOutbox, with a clock the test moves, a server the walk answers, this browser's
//    storage, the stream's state and reloads) is driven through EVERY sequence of symbols from the full alphabet, from
//    four starts (a new message; a request another tab sent that the stream shows; a kept message of a request older
//    than the stream's replay, the check's Y4; a kept message not confirmed yet), with a small budget so the walk ends,
//    to a depth beyond the budget. The alphabet: every answer a post can get (202 started, alive, null writer; a 200
//    that is not the route's answer; 422, 409, 404 final; 429 with and without Retry-After; 503 pending; 500; a network
//    error; a post that never answers) and every other thing that can happen (the stream shows the request moved on,
//    words come, a reload, a second tab that ended it, Remove, Retry; and the stream never showing it, which is every
//    answer that comes without a stream event). For every sequence, after every symbol: the posts since the budget
//    began are at most the budget; an item that is held is never held longer than a fixed number of symbols; an
//    ended item is removed or failed; a failed item shows Retry and Remove and a held one Remove; nothing is kept in
//    storage for a removed item; a request that was answered is never posted again.
// 3. The real budget: every answer, and every pair of answers, repeated for ever: at most BUDGET.posts posts and an
//    end within BUDGET.lifeMs.
import test from 'node:test'
import assert from 'node:assert/strict'
import { ANSWERS, BUDGET, EVENTS, LIFE, advance, createOutbox, itemActions } from './requestStream.js'
import { OUTBOX_PREFIX } from '../../lib/keptOutbox.js'
import { memoryStorage, routeAnswer, testClock } from './deliveryFakes.mjs'

const never = () => new Promise(() => {})
const HELD = ['waiting', 'sent']

// ------------------------------------------------------------------ 1. the table

test('the table: every state answers every event, every held state can end both ways, failed can be acted on', () => {
  assert.deepEqual(Object.keys(LIFE).sort(), ['failed', 'removed', 'sent', 'waiting'])
  for (const [state, rows] of Object.entries(LIFE)) {
    for (const [event, [next, action]] of Object.entries(rows)) {
      assert.ok(EVENTS.includes(event), `${state} x ${event}: an event of the alphabet`)
      assert.ok(Object.keys(LIFE).includes(next), `${state} x ${event}: a state`)
      assert.ok(['post', 'confirm', 'later', 'watch', 'refused', 'spent', 'dead', 'forget', 'fresh', 'none'].includes(action), action)
    }
  }
  for (const state of HELD) {
    const ends = Object.values(LIFE[state]).map(([next]) => next)
    assert.ok(ends.includes('removed') && ends.includes('failed'), `${state} can end both ways`)
    for (const answer of ANSWERS) assert.ok(LIFE[state][answer], `${state} has a row for the answer ${answer}`)
    for (const event of ['due', 'settled', 'progress', 'spent', 'dead', 'remove']) assert.ok(LIFE[state][event], `${state} x ${event}`)
    assert.equal(LIFE[state].retry, undefined, 'Retry only for a failed item')
  }
  assert.deepEqual(LIFE.failed.retry, ['waiting', 'fresh'])
  assert.deepEqual(LIFE.failed.remove, ['removed', 'forget'])
  assert.deepEqual(Object.keys(LIFE.removed), [], 'removed is the end')
  // the budget is checked before every post: `due` with no budget left is never a post
  const out = { status: 'waiting', posts: BUDGET.posts, spentMs: 0, mark: 0 }
  assert.equal(advance(out, 'due', { now: 0 }).action, 'spent')
  assert.equal(advance({ ...out, posts: 0, spentMs: BUDGET.lifeMs }, 'due', { now: 0 }).action, 'spent')
  assert.equal(advance({ ...out, posts: 0, confirmed: true, takeovers: BUDGET.takeovers }, 'due', { now: 0 }).action, 'dead')
  assert.equal(advance({ ...out, posts: 0 }, 'due', { now: 0 }).action, 'post')
  // a take-over counts whatever the item's state was when it came (the check's Y5)
  for (const status of HELD) {
    assert.equal(advance({ status, confirmed: true, takeovers: 0, mark: 0 }, 'started', { now: 0 }).item.takeovers, 1, status)
  }
  // Retry: a fresh budget
  const again = advance({ status: 'failed', posts: 9, spentMs: 9, takeovers: 2, confirmed: true, streak: 4, reason: 'no_reply' }, 'retry', { now: 5 }).item
  assert.deepEqual([again.status, again.posts, again.spentMs, again.takeovers, again.confirmed, again.streak, again.reason],
    ['waiting', 0, 0, 0, false, 0, undefined])
})

// ------------------------------------------------------------------ 2. the walk

const WALK = Object.freeze({ ...BUDGET, posts: 2, takeovers: 1, lifeMs: 40000, postMs: 10000, retryAfterMaxMs: 20000 })
const STEP_MS = 20000                      // the time words take to come
const MESSAGE = 'Find the solar tenders'

// the answers a post can get
const ANSWER = {
  started: (id) => ({ status: 202, body: routeAnswer(id, 'started') }),
  alive: (id) => ({ status: 202, body: routeAnswer(id, 'alive') }),
  ended: (id) => ({ status: 202, body: routeAnswer(id, null) }),
  foreign: () => ({ status: 200, html: true }),
  final422: () => ({ status: 422, body: { detail: 'invalid' } }),
  conflict409: () => ({ status: 409, body: { detail: 'request_conflict' } }),
  notFound404: () => ({ status: 404, body: { detail: 'unavailable' } }),
  busy429: () => ({ status: 429, body: { detail: 'busy' } }),
  busy429After: () => ({ status: 429, body: { detail: 'busy' }, retryAfter: '30' }),
  pending503: () => ({ status: 503, body: { detail: 'try_again' } }),
  error500: () => ({ status: 500, body: null }),
  network: () => 'drop',
  timeout: () => 'hang',
}
const OTHER = ['moved', 'progress', 'reload', 'otherTab', 'remove', 'retry']
const ALPHABET = [...Object.keys(ANSWER), ...OTHER]
// held, an item takes at most: WALK.posts answers that post, one answer the budget refuses, 2 reloads (the walk's cap),
// lifeMs / STEP_MS word events, one second tab; then it has ended
const BOUND = WALK.posts + 1 + 2 + Math.ceil(WALK.lifeMs / STEP_MS) + 1
const DEPTH = BOUND + 3                    // beyond the budget
// Retry starts a fresh budget: the walk checks the fresh budget after a Retry, and walks what follows from the starts
// `retried` and `retriedShown` (a failed message, Retry pressed), so one budget is walked per sequence
const failedSeed = { id: 'q-kept', message: MESSAGE, status: 'failed', reason: 'unreachable', confirmed: true, posts: 2, takeovers: 1 }

const STARTS = {
  fresh: { seed: null, shown: false },
  shown: { seed: null, shown: true },
  keptOld: { seed: { id: 'q-kept', message: MESSAGE, status: 'sent', confirmed: true, posts: 0 }, shown: false },
  keptWaiting: { seed: { id: 'q-kept', message: MESSAGE, status: 'waiting', retryable: true, posts: 1 }, shown: false },
  retried: { seed: failedSeed, shown: false, retry: true },
  retriedShown: { seed: failedSeed, shown: true, retry: true },
}

function walkServer() {
  const srv = { posts: [], pending: null }
  srv.request = (path, init = {}) => new Promise((resolve, reject) => {
    const body = init.body ? JSON.parse(init.body) : null
    srv.posts.push(body.id)
    srv.pending = { resolve, reject, id: body.id }
  })
  return srv
}

function respond(p, got) {
  if (got === 'drop') return p.reject(new TypeError('Failed to fetch'))
  if (got.html) return p.resolve({ status: 200, headers: { get: () => null }, json: async () => { throw new SyntaxError('<html>') } })
  return p.resolve({ status: got.status, headers: { get: h => (h.toLowerCase() === 'retry-after' && got.retryAfter ? got.retryAfter : null) },
    json: async () => got.body })
}

async function world(start) {
  const { seed, shown, retry } = STARTS[start]
  const storage = memoryStorage(seed ? { [`${OUTBOX_PREFIX}c1`]: JSON.stringify([seed]) } : {})
  const clock = testClock()
  const srv = walkServer()
  const w = { storage, clock, srv, shown, moved: false, words: 0, answered: false, reloads: 0, retries: 0, otherTabs: 0,
    id: seed ? seed.id : 'q-new', start: 0, startPosts: 0, since: 0, budgetPosts: WALK.posts - (seed ? seed.posts : 0), outbox: null }
  w.open = () => {
    w.outbox = createOutbox({ backend: srv, cid: 'c1', sleep: clock.sleep, now: clock.now, online: never, offline: () => false,
      storage, budget: WALK })
    if (w.shown) w.outbox.observe(streamOf(w))
  }
  w.open()
  if (start === 'fresh') w.outbox.send(MESSAGE, { id: w.id })
  if (retry) {
    w.retries = 1
    w.budgetPosts = WALK.posts
    w.outbox.resend(w.id)
  }
  await clock.settle()
  return w
}

function streamOf(w) {
  if (!w.shown) return { order: [], requests: {}, live: {} }
  const req = w.moved ? { id: w.id, message: MESSAGE, outcome: 'answer', state: 'answered' } : { id: w.id, message: MESSAGE, state: 'received' }
  return { order: [w.id], requests: { [w.id]: req }, live: w.words ? { [w.id]: { text: 'x'.repeat(w.words) } } : {} }
}

const itemOf = (w) => w.outbox.items().find(i => i.id === w.id) || null
const stored = (w) => (w.storage.getItem(`${OUTBOX_PREFIX}c1`) || '').includes(w.id)
const heldItem = (w) => { const i = itemOf(w); return !!i && HELD.includes(i.status) }

/** One symbol. Returns false when it cannot happen here. */
async function play(w, symbol) {
  const { clock, srv } = w
  const before = itemOf(w)
  if (ANSWER[symbol]) {
    if (!before || !HELD.includes(before.status)) return false
    // the stream shows nothing: time passes until the item is posted (or its budget ends it)
    for (let i = 0; i < 100 && !srv.pending && heldItem(w); i += 1) if (!(await clock.next())) break
    if (!srv.pending) return 'no post'
    const p = srv.pending
    srv.pending = null
    // after a second tab saw the request end, the route can only say so (writer null)
    const got = w.otherEnded ? ANSWER.ended(p.id) : ANSWER[symbol](p.id)
    if (got === 'hang') await clock.pass(WALK.postMs)
    else respond(p, got)
    if (symbol === 'ended' || w.otherEnded) { w.answered = true; w.moved = true }
    await clock.settle()
    return true
  }
  if (symbol === 'moved') {
    if (!before) return false
    w.shown = true
    w.moved = true
    w.answered = true
    w.outbox.observe(streamOf(w))
  } else if (symbol === 'progress') {
    if (!before || !HELD.includes(before.status) || w.moved) return false
    w.shown = true
    w.words += 1
    w.outbox.observe(streamOf(w))
    await clock.pass(STEP_MS)
  } else if (symbol === 'reload') {
    if (w.reloads >= 2) return false
    w.reloads += 1
    w.outbox.stop()
    srv.pending = null                        // the post under way is lost with the tab
    w.open()
  } else if (symbol === 'otherTab') {
    // a second tab of the chat saw the request end and dropped it from storage (and the stream shows the end)
    if (!before || w.otherTabs >= 1) return false
    w.otherTabs += 1
    const list = JSON.parse(w.storage.getItem(`${OUTBOX_PREFIX}c1`) || '[]').filter(i => i.id !== w.id)
    if (list.length) w.storage.setItem(`${OUTBOX_PREFIX}c1`, JSON.stringify(list))
    else w.storage.removeItem(`${OUTBOX_PREFIX}c1`)
    // this screen learns it from the stream when the stream shows the request, else from its next post's answer
    w.otherEnded = true
    w.otherPosts = srv.posts.length
    w.moved = true
    if (w.shown) { w.answered = true; w.outbox.observe(streamOf(w)) }
  } else if (symbol === 'remove') {
    if (!before) return false
    w.outbox.discard(w.id)
  } else if (symbol === 'retry') {
    if (!before || before.status !== 'failed' || w.retries >= 1) return false
    w.retries += 1
    w.startPosts = srv.posts.length
    w.budgetPosts = WALK.posts
    w.since = -1
    w.outbox.resend(w.id)
    await clock.settle()
    const fresh = itemOf(w)
    assert.ok(fresh && HELD.includes(fresh.status) && fresh.posts <= 1 && fresh.takeovers === 0 && !fresh.reason,
      'Retry starts a fresh budget')
    w.retriedHere = true                     // what follows is walked from the starts `retried` and `retriedShown`
    return true
  }
  await clock.settle()
  // a request the stream shows held again by a new screen (after a reload) starts a budget of its own
  // (what follows is the start `shown`: the walk checks the fresh budget here and ends the sequence)
  if (!before && itemOf(w)) {
    const again = itemOf(w)
    assert.ok(again.adopted && again.posts === 0 && again.status === 'sent', 'a request held again starts a fresh budget')
    w.startPosts = srv.posts.length
    w.budgetPosts = WALK.posts
    w.since = -1
    w.retriedHere = true
  }
  return true
}

/** The properties, after every symbol of every sequence. */
function check(w, path) {
  const item = itemOf(w)
  const at = path.join(' ')
  const since = w.srv.posts.length - w.startPosts
  assert.ok(since <= w.budgetPosts, `posts beyond the budget (${since}): ${at}`)
  if (w.otherEnded) assert.ok(w.srv.posts.length - w.otherPosts <= 1, `posted more than once after another tab saw the end: ${at}`)
  if (w.answered) assert.equal(w.srv.posts.length, w.answeredPosts ?? (w.answeredPosts = w.srv.posts.length), `an answered request posted again: ${at}`)
  if (!item) {
    assert.ok(!stored(w), `a removed item is still kept: ${at}`)
    return
  }
  assert.ok(['waiting', 'sent', 'failed'].includes(item.status), `${item.status}: ${at}`)
  if (item.status === 'failed') {
    assert.deepEqual(itemActions(item), ['retry', 'remove'], `failed without Retry and Remove: ${at}`)
    assert.ok(['refused', 'unreachable', 'no_reply'].includes(item.reason), `a failed item says why: ${at}`)
  } else {
    assert.ok(itemActions(item).includes('remove'), `held without Remove: ${at}`)
    assert.ok(w.since <= BOUND, `held for more than ${BOUND} symbols: ${at}`)
  }
}

async function replay(start, path) {
  const w = await world(start)
  check(w, [start])
  const done = []
  for (const symbol of path) {
    const was = itemOf(w)
    const got = await play(w, symbol)
    if (got === false) return null
    done.push(symbol)
    w.since += 1
    if (was && was.status === 'failed') w.since = 0
    check(w, [start, ...done])
  }
  return w
}

async function walk(start, stats) {
  const stack = [[]]
  while (stack.length) {
    const path = stack.pop()
    const w = await replay(start, path)
    if (!w) continue
    w.outbox.stop()
    stats.sequences += 1
    if (path.length) stats.symbols += 1
    stats.deepest = Math.max(stats.deepest, path.length)
    const item = itemOf(w)
    if (process.env.KALMEX_WALK_PROGRESS && stats.sequences % 2000 === 0) console.log(start, stats.sequences, stack.length, path.join(' '))
    if (w.retriedHere) { stats.leaves += 1; continue }
    if (path.length >= DEPTH) {
      assert.ok(!item || item.status === 'failed', `still held at the depth limit: ${[start, ...path].join(' ')}`)
      stats.leaves += 1
      continue
    }
    // when the budget will refuse the next post, every answer finds no post and ends the same way: walk one of them
    // and after another tab saw the end, every answer is the route's "it ended"
    const refused = item && HELD.includes(item.status) &&
      (w.otherEnded || item.posts >= WALK.posts || (item.confirmed && item.takeovers >= WALK.takeovers))
    let children = 0
    let oneAnswer = false
    for (const symbol of ALPHABET) {
      const held = !!item && HELD.includes(item.status)
      if (ANSWER[symbol] && (!held || (refused && oneAnswer))) continue
      if (ANSWER[symbol]) oneAnswer = true
      if (!item && !(symbol === 'reload' && w.shown && !w.moved)) continue
      if (item && item.status === 'failed' && !['retry', 'remove', 'moved', 'reload'].includes(symbol)) continue
      if (symbol === 'reload' && w.reloads >= 2) continue
      if (symbol === 'retry' && w.retries >= 1) continue
      if (symbol === 'otherTab' && w.otherTabs >= 1) continue
      if (symbol === 'progress' && w.moved) continue
      stack.push([...path, symbol])
      children += 1
    }
    if (!children) stats.leaves += 1
  }
}

test('the walk: every sequence of every answer and event ends within the budget, with a way to act, and nothing kept', async () => {
  const totals = {}
  for (const start of Object.keys(STARTS)) {
    const stats = { sequences: 0, leaves: 0, deepest: 0, symbols: 0 }
    await walk(start, stats)
    totals[start] = stats
    assert.ok(stats.sequences > 20, `${start}: the walk ran (${stats.sequences})`)
  }
  const all = Object.values(totals).reduce((n, s) => n + s.sequences, 0)
  console.log(`[outbox walk] alphabet ${ALPHABET.length} symbols, budget ${WALK.posts} posts / ${WALK.lifeMs} ms / ` +
    `${WALK.takeovers} take-over, bound ${BOUND}, depth ${DEPTH}: ${all} sequences walked ` +
    Object.entries(totals).map(([k, s]) => `${k} ${s.sequences} (${s.leaves} ended, deepest ${s.deepest})`).join(', '))
})

// ------------------------------------------------------------------ 3. the real budget

async function forever(answers) {
  const clock = testClock()
  const srv = walkServer()
  const storage = memoryStorage()
  const outbox = createOutbox({ backend: srv, cid: 'c1', sleep: clock.sleep, now: clock.now, online: never, offline: () => false, storage })
  outbox.send(MESSAGE, { id: 'q1' })
  let n = 0
  for (let i = 0; i < 10000; i += 1) {
    await clock.settle()
    if (srv.pending) {
      const p = srv.pending
      srv.pending = null
      const got = ANSWER[answers[n % answers.length]](p.id)
      n += 1
      if (got !== 'hang') respond(p, got)
      continue
    }
    const item = outbox.items()[0]
    if (!item || !HELD.includes(item.status)) break
    if (!(await clock.next())) break
  }
  const item = outbox.items()[0]
  outbox.stop()
  return { posts: srv.posts.length, at: clock.now(), item, kept: storage.getItem(`${OUTBOX_PREFIX}c1`) }
}

test('the real budget: every answer and every pair of answers, for ever, ends within BUDGET.posts posts and BUDGET.lifeMs', async () => {
  const names = Object.keys(ANSWER)
  let runs = 0
  for (const a of names) {
    for (const b of [null, ...names]) {
      const { posts, at, item, kept } = await forever(b ? [a, b] : [a])
      const what = b ? `${a} then ${b}` : a
      assert.ok(posts <= BUDGET.posts, `${what}: ${posts} posts`)
      assert.ok(at <= BUDGET.lifeMs + BUDGET.postMs, `${what}: ended at ${at} ms`)
      if (item) {
        assert.equal(item.status, 'failed', `${what}: ends failed or removed`)
        assert.deepEqual(itemActions(item), ['retry', 'remove'])
      } else {
        assert.equal(kept, null, `${what}: nothing kept`)
      }
      runs += 1
    }
  }
  assert.equal(runs, 13 * 14)
})

// ------------------------------------------------------------------ 4. time counts in every held state (B3 check 5)

test('the time budget counts a sent item too: words every 10 s for longer than BUDGET.lifeMs end it', () => {
  // the fifth check's plant M5 (only `waiting` time counted) got through every test above: in the walk, nudges end a
  // `sent` item by its posts before its time runs out. Here words keep coming every 10 s, so the item is never nudged
  // and never posted again: only its time can end it, and it must, within BUDGET.lifeMs of the time it is held.
  let now = 0
  let item = { id: 'q1', status: 'waiting', posts: 0, spentMs: 0, mark: 0 }
  ;({ item } = advance(item, 'due', { now }))
  ;({ item } = advance(item, 'started', { now }))
  assert.equal(item.status, 'sent')
  const posts = item.posts
  while (item.status === 'sent' && now <= BUDGET.lifeMs + 60000) {
    now += 10000
    ;({ item } = advance(item, 'progress', { now }))
    ;({ item } = advance(item, 'tick', { now }))
  }
  assert.equal(item.status, 'failed')
  assert.equal(item.reason, 'no_reply')
  assert.equal(item.posts, posts, 'never posted again while words came')
  assert.ok(now >= BUDGET.lifeMs && now <= BUDGET.lifeMs + 10000, `ended at ${now} ms`)
  assert.deepEqual(itemActions(item).sort(), ['remove', 'retry'])
})
