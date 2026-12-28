// B5-OUT1, the generated walk of one outgoing item (outbox design review 4.2).
// For each kind, from its applicable starts (new;
// stored waiting; stored failed; adopted from the stream), the real outbox (createOutbox, a clock the test moves, a
// budget of 4 posts, this browser's storage) and the real reducer are driven through every sequence, to depth 7, of the
// alphabet: every row of the HTTP answers table of the kind's route (read from the spec) and a post that never answers;
// the stream's facts (receipt, receipt and form.answered together, form.answered by its own id alone, by another id,
// words, an outcome, request.state failed, approval.decided, a keepalive, a replay from
// 0); the person (tap, Retry, Remove) and a reload. Worlds that reach the same state are walked once (the state holds
// everything a later step reads), so every sequence is covered. After every step the eight checks of 4.2 run:
//   1 each item has one anchor and its place is drawn; at most one live tap item per form
//   2 "Sent" only after a 2xx of the route's shape or once witnessed
//   3 a way forward: a drawn item has a control, or is held (its budget ends it), or waits on a request the server has
//   4 no post after an item ended; an ended item is not in storage
//   5 idempotence: the same stream state again, or a replay from 0, changes nothing
//   6 order independence: an answer and a stream fact, in either order, end the same (checked at every state to depth 2)
//   7 reload equality: a reload draws the same lines and buttons (memory-only ends excepted, REVIEW 2.2)
//   8 one tap id per form until Remove, a new id after it, the old id never posted again
// 9 the choices are offered only while the form is open (formOpen), and the line "That choice did not go
//     through. Choose again." only under choices a failed tap gave back; the stream's form.answered of a new tap is
//     walked once a tap failed (the form open again)
// The column draws `lookOf` and nothing else: the last test renders it for one example of every look the walk reached.
import assert from 'node:assert/strict'
import { BUDGET, createOutbox, formTap } from './requestStream.js'
import { ANSWER_STOP, KINDS, answerOfStop, askLook, factsOf, lookOf, pressOf, rowsOf, tapOf } from './outgoing.js'
import { choicesOf, formOpen, initialState, reduce, tapFailedOf } from './requestState.js'
import { OUTBOX_PREFIX } from '../../lib/keptOutbox.js'
import { answerFor, byTestId, chatScreen, memoryStorage, testClock } from './deliveryFakes.mjs'
import { ev, received, routing, words } from './eventFakes.mjs'

const WALK = Object.freeze({ ...BUDGET, posts: 4 })
// every check runs depth 5 (`npm run test:walk`); the nightly run is depth 7 (`npm run test:walk:nightly`, which sets
// KALMEX_WALK_DEPTH=7; scripts/walk.mjs). The named test D1 in outgoing.places.test.mjs holds the plant only depth 7 caught.
const DEPTH = Number(process.env.KALMEX_WALK_DEPTH || 5)
const DIAMOND_DEPTH = 2
const KEY = `${OUTBOX_PREFIX}c1`
const ME = 'p1'
const never = () => new Promise(() => {})
// This world uses only promise jobs and the fake clock. One event-loop turn drains its jobs.
const walkClock = () => testClock({ settleTurns: 1 })

const form = id => ({ form_id: id, title: 'Confirm', for_tool: null, work_item_id: 'w1', purpose: 'confirm', action: 'stop',
  fields: [{ key: 'confirm', kind: 'choice', required: true, options: ['Stop Solar tenders', 'Not now'] }] })
const answerEv = (seq, rid, kind, text, extra = {}) => ev(seq, 'answer.committed', rid, { kind, text, text_chars: text.length, notes: [], links: [], outputs: [], ...extra })
const BASE = {
  message: () => [],
  retry: () => [received(1, 'q0', 'Hi'), ev(2, 'request.state', 'q0', { state: 'failed', failure: { plain_key: 'failed' } })],
  tap: () => [received(1, 'q1', 'Stop it'), ev(2, 'request.outcome', 'q1', { outcome: 'ask', routing: routing() }), answerEv(3, 'q1', 'ask', 'Tap.', { form: form('q1') })],
  stop: () => [received(1, 'q1', 'Write me a story'), words('q1', 0, 'The baker opened before dawn. ')],
  decide: () => [...WORKF(), ev(7, 'approval.opened', 'q1', { approval_id: 'a1', title: 'Send the offer' })],
}
function WORKF() {
  return [received(1, 'q1', 'Find tenders'), ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: routing() }),
    ev(3, 'ack.committed', 'q1', { text: 'On it.' }), ev(4, 'work.created', 'q1', { work_item_id: 'w1', title: 'Solar tenders' }),
    ev(5, 'request.state', 'q1', { state: 'working' }), ev(6, 'work.state', 'q1', { work_item_id: 'w1', state: 'running' })]
}
const ITEM = {
  message: { id: 'x1', message: 'Hi' },
  retry: { id: 'x1', message: 'Hi', kind: 'retry', target: 'q0', origin: 'retry', originRef: 'q0' },
  tap: { id: 'x1', message: 'Stop Solar tenders', origin: 'form', originRef: 'q1', values: { choice: 0 } },
  stop: { id: `stop:${ANSWER_STOP}q1`, message: '', kind: 'stop', target: `${ANSWER_STOP}q1` },
  decide: { id: 'c1', message: '', kind: 'decide', target: 'a1', approve: true },
}
export const STARTS = { message: ['new', 'storedWaiting', 'storedFailed', 'adopted'], retry: ['new', 'storedWaiting', 'storedFailed', 'adopted'],
  tap: ['new', 'storedWaiting', 'storedFailed', 'adopted'], stop: ['new', 'storedWaiting', 'storedFailed'], decide: ['new', 'storedWaiting', 'storedFailed'] }
// Depth-five counts from the original walker. New states can increase these floors.
const MESSAGE_STEPS = { new: 14578, storedWaiting: 12302, storedFailed: 5447, adopted: 16157 }
const MINIMUM_STEPS = {
  message: MESSAGE_STEPS,
  retry: MESSAGE_STEPS,
  tap: { new: 32968, storedWaiting: 31301, storedFailed: 15293, adopted: 15924 },
  stop: { new: 1733, storedWaiting: 1834, storedFailed: 1133 },
  decide: { new: 1353, storedWaiting: 1429, storedFailed: 875 },
}
const FACTS = {
  message: ['receipt', 'words', 'moved', 'failedState', 'keepalive', 'replay'],
  retry: ['receipt', 'words', 'moved', 'failedState', 'keepalive', 'replay'],
  tap: ['receipt', 'receiptAnswered', 'answeredOwn', 'answeredOther', 'words', 'moved', 'failedState', 'keepalive', 'replay'],
  stop: ['answerFailed', 'answerEnded', 'keepalive', 'replay'],
  decide: ['decided', 'keepalive', 'replay'],
}
const httpSymbol = row => `http ${row.status} ${row.reason}`
const ANSWERS = Object.fromEntries(Object.keys(STARTS).map(kind => [
  kind, new Map(rowsOf(KINDS[kind].route).toReversed().map(row => [httpSymbol(row), row])),
]))
// Exercise both sides of the watch, safe retry and lifetime deadlines, including adopted
// messages that can now only receive stream facts or time out.
const elapsed = new Map([1000, 2000, WALK.watchMs - 1, WALK.watchMs, WALK.postMs - 1, WALK.postMs,
  WALK.postMs + 1, 300000, 300001, WALK.lifeMs - 1, WALK.lifeMs].map(ms => ['wait ' + ms, ms]))
const alphabet = kind => [...rowsOf(KINDS[kind].route).map(httpSymbol), 'hang',
  ...FACTS[kind], ...(['message', 'retry'].includes(kind) ? elapsed.keys() : []), ...(kind === 'tap' ? ['tap'] : []), 'retry', 'remove', 'reload']

// ------------------------------------------------------------------ one world

function walkServer() {
  const srv = { posts: [], pending: null }
  srv.request = (path, init = {}) => new Promise((resolve, reject) => {
    const body = init.body ? JSON.parse(init.body) : null
    const id = body?.id ?? body?.click ?? (path.endsWith('/stop') ? `stop:${ANSWER_STOP}${path.split('/').at(-2)}` : null)
    srv.posts.push(id)
    srv.pending = { resolve, reject, id }
  })
  return srv
}

const fold = (frames, s = initialState()) => frames.reduce((x, f) => reduce(x, f).state, s)
const seeds = new Map()

function streamSeed(kind, start) {
  const key = `${kind}/${start === 'adopted' ? 'adopted' : 'base'}`
  if (!seeds.has(key)) {
    const frames = BASE[kind]()
    if (start === 'adopted') {
      frames.push(kind === 'tap' ? received(9, 'x1', 'Stop Solar tenders', { origin: 'form', origin_ref: 'q1', author_id: 'p2' })
        : received(9, 'x1', 'Hi', kind === 'retry' ? { origin: 'retry', origin_ref: 'q0' } : {}))
    }
    seeds.set(key, { frames, state: fold(frames) })
  }
  return seeds.get(key)
}

async function world(kind, start) {
  const clock = walkClock()
  const srv = walkServer()
  const seed = { ...ITEM[kind], status: start === 'storedFailed' ? 'failed' : 'waiting', reason: start === 'storedFailed' ? 'unreachable' : undefined, posts: 1 }
  if (start === 'storedPreflight') seed.retryable = true
  const storage = memoryStorage(start.startsWith('stored') ? { [KEY]: JSON.stringify([seed]) } : {})
  // Reducer state is read-only. Each replay gets its own mutable frame list, clock, storage and outbox.
  const { frames, state } = streamSeed(kind, start)
  const w = { kind, start, clock, srv, storage, frames: [...frames], state, seq: 20, reloads: 0, tapIds: [], endedPosts: new Map(), changes: 0 }
  w.open = () => {
    w.box = createOutbox({ backend: srv, cid: 'c1', storage, sleep: clock.sleep, now: clock.now, online: never, offline: () => false,
      budget: WALK, onChange: () => { w.changes += 1 } })
    w.box.observe(w.state)
  }
  w.open()
  if (start === 'new') {
    if (kind === 'tap') personTap(w)
    else w.box.send(ITEM[kind].message, { ...ITEM[kind] })
  }
  await clock.settle()
  return w
}
const live = w => w.box.items()
const ended = w => w.box.ended()
const mine = w => live(w).find(i => i.kind === w.kind) || null

function tappableChoice(w) {
  const choice = choicesOf(w.state, 'q1', { me: ME })
  // the person taps only what the ask's look offers (B5-OUT2: no record of pressed forms outside the look)
  return pressOf(askLook('q1', w.state, { live: live(w), ended: ended(w) }, !!choice?.tappable), 'choices') ? choice : null
}
function personTap(w, choice = tappableChoice(w)) {
  if (!choice) return
  const item = formTap({ formId: 'q1', ...choice.options[0] }, live(w))
  w.tapIds.push(item.id)
  w.box.send(item.message, item)
}
const currentId = w => (w.kind === 'tap' ? (tapOf('q1', live(w), ended(w))?.id ?? (w.start === 'adopted' ? 'x1' : null)) : ITEM[w.kind].id)

function push(w, frames) {
  for (const f of frames) w.frames.push(f)
  w.state = fold(frames, w.state)
  w.box.observe(w.state)
}

const isHeld = item => item && ['waiting', 'sent'].includes(item.status)

function canPlay(w, symbol, item, id) {
  // Another device may already be showing the request while its first notes are in flight.
  if (elapsed.has(symbol)) return isHeld(item) && (elapsed.get(symbol) >= WALK.watchMs - 1 || w.start === 'adopted')
  if (symbol.startsWith('http ') || symbol === 'hang') {
    // A receipt can cancel the scheduled resend. A response to a POST never made
    // cannot be reordered with it. The explicit clock steps still exercise expiry.
    if (['message', 'retry'].includes(w.kind) && item?.status === 'sent' && !w.srv.pending) return false
    return isHeld(item)
  }
  const { state } = w
  const request = state.requests[id]
  switch (symbol) {
    case 'receipt': return id && !request?.receivedSeq
    case 'receiptAnswered':
    case 'answeredOwn': return id && formOpen(state, 'q1')
    case 'answeredOther': return formOpen(state, 'q1')
    case 'words': return id && request?.receivedSeq && !request.outcome
    case 'moved': return id && request?.receivedSeq && !request.answer
    case 'failedState': return id && request?.receivedSeq && !['failed', 'answered'].includes(request.state)
    case 'answerFailed':
    case 'answerEnded': return !['failed', 'answered'].includes(state.requests.q1?.state)
    case 'decided': return !state.approvals.a1?.decided
    case 'tap': return !!tappableChoice(w)
    case 'retry': return item?.status === 'failed'
    case 'remove': return !!item
    case 'reload': return w.reloads < 1
    case 'keepalive':
    case 'replay': return true
    default: throw new Error(symbol)
  }
}

/** One symbol. Returns false when it cannot happen here. */
async function play(w, symbol) {
  const { clock, srv } = w
  const item = mine(w)
  const isAnswer = symbol.startsWith('http ') || symbol === 'hang'
  const id = isAnswer ? null : currentId(w)
  if (!canPlay(w, symbol, item, id)) return false
  if (elapsed.has(symbol)) {
    const released = !!item.letGo
    const posts = srv.posts.length
    await clock.pass(elapsed.get(symbol))
    // known and not let go: after the record's own `try_again` nobody writes the answer, one send again is due
    if (!released && (item.status === 'sent' || item.witnessed || item.confirmed)) {
      assert.equal(srv.posts.length, posts, 'no automatic resend once the message is known')
    }
    return true
  }
  if (isAnswer) {
    for (let i = 0; i < 200 && !srv.pending && mine(w) && ['waiting', 'sent'].includes(mine(w).status); i += 1) if (!(await clock.next())) break
    if (!srv.pending) return 'no post'
    const p = srv.pending
    srv.pending = null
    if (symbol === 'hang') await clock.pass(WALK.postMs)
    else {
      const row = ANSWERS[w.kind].get(symbol)
      const a = answerFor(KINDS[w.kind].route, row, p.id)
      if (a.status === null) p.reject(new TypeError('Failed to fetch'))
      else p.resolve({ status: a.status, headers: { get: () => null }, json: async () => a.body })
    }
    await clock.settle()
    return true
  }
  const s = () => ++w.seq
  const rid = w.kind === 'stop' || w.kind === 'decide' ? 'q1' : id
  switch (symbol) {
    case 'receipt':
      push(w, [received(s(), id, ITEM[w.kind].message || 'Hi', w.kind === 'tap' ? { origin: 'form', origin_ref: 'q1' } : w.kind === 'retry' ? { origin: 'retry', origin_ref: 'q0' } : {})]); break
    case 'receiptAnswered':
      push(w, [received(s(), id, 'Stop Solar tenders', { origin: 'form', origin_ref: 'q1' }), ev(s(), 'form.answered', id, { form_request_id: 'q1', by_request_id: id })]); break
    case 'answeredOwn':
      push(w, [ev(s(), 'form.answered', id, { form_request_id: 'q1', by_request_id: id })]); break
    case 'answeredOther':
      push(w, [received(s(), 'y9', 'Stop Solar tenders', { origin: 'form', origin_ref: 'q1', author_id: 'p2' }), ev(s(), 'form.answered', 'y9', { form_request_id: 'q1', by_request_id: 'y9' })]); break
    case 'words':
      push(w, [{ type: 'text', request_id: id, part: 'answer', by: 'conversation', at: 0, text: `w${w.seq++}`, attempt: 1, generation: w.seq }]); break
    case 'moved':
      push(w, [ev(s(), 'request.outcome', id, { outcome: 'answer', routing: routing() }), answerEv(s(), id, 'answer', 'Done.'), ev(s(), 'request.state', id, { state: 'answered' })]); break
    case 'failedState':
      push(w, [ev(s(), 'request.state', id, { state: 'failed', failure: { plain_key: 'failed' } })]); break
    case 'answerFailed':
      push(w, [ev(s(), 'request.state', rid, { state: 'failed', failure: { plain_key: 'failed' } })]); break
    case 'answerEnded':
      push(w, [ev(s(), 'request.outcome', rid, { outcome: 'answer', routing: routing() }), answerEv(s(), rid, 'answer', 'Done.'),
        ev(s(), 'request.state', rid, { state: 'answered' })]); break
    case 'decided':
      push(w, [ev(s(), 'approval.decided', rid, { approval_id: 'a1' })]); break
    case 'keepalive': w.box.observe(w.state); break
    case 'replay': w.state = fold(w.frames); w.box.observe(w.state); break
    case 'tap': personTap(w); break
    case 'retry': w.box.resend(item.id); break
    case 'remove': w.box.discard(item.id); break
    case 'reload':
      w.reloads += 1
      w.box.stop()
      srv.pending = null
      w.open(); break
    default: throw new Error(symbol)
  }
  await clock.settle()
  return true
}

// ------------------------------------------------------------------ the checks

const lookSig = (l) => (l && (l.line || l.buttons.length) ? `${l.line || '-'}|${l.buttons.join(',')}|${l.disabled ? 'd' : ''}` : 'none')
function placeDrawn(item, look, state) {
  if (!look) return true
  return { row: !!state.requests[item.id]?.receivedSeq, ask: !!state.requests[item.target]?.answer, outbox: true,
    work: !!state.work[item.target], answer: !!state.requests[answerOfStop(item.target)], approval: !!state.approvals[item.target] }[look.anchor]
}

function check(w, path) {
  const at = `${w.kind}/${w.start}: ${path.join(' ')}`
  const items = [...live(w), ...ended(w)]
  // 1 one anchor, drawn; at most one live tap item per form
  for (const item of items) {
    const look = lookOf(item, w.state)
    assert.ok(placeDrawn(item, look, w.state), `1: the anchor ${look?.anchor} of ${item.id} is not drawn: ${at}`)
  }
  assert.ok(live(w).filter(i => i.kind === 'tap' && i.target === 'q1').length <= 1, `1/8: two live taps of one form: ${at}`)
  // 2 "Sent"
  for (const item of live(w)) {
    const look = lookOf(item, w.state)
    if (look?.line === 'choiceSent' || look?.askView === 'tapped') {
      assert.ok(item.confirmed || item.witnessed || factsOf(item, w.state).witnessed, `2: "Sent" with no 2xx and not witnessed: ${at}`)
    }
  }
  // 3 a way forward
  for (const item of live(w)) {
    const look = lookOf(item, w.state)
    if (item.status === 'failed') {
      const ok = look && look.buttons.length > 0
      const targetGone = (item.kind === 'stop' || item.kind === 'decide') && !look
      assert.ok(ok || targetGone, `3: a failed ${item.kind} with no control: ${at}`)
    } else assert.ok(['waiting', 'sent'].includes(item.status), `3: ${item.status}: ${at}`)
  }
  // 4 no post after an item ended; an ended item is not stored
  const kept = w.storage.getItem(KEY) || ''
  for (const item of ended(w)) {
    if (!w.endedPosts.has(item.id)) w.endedPosts.set(item.id, w.srv.posts.filter(p => p === item.id).length)
    assert.equal(w.srv.posts.filter(p => p === item.id).length, w.endedPosts.get(item.id), `4: ${item.id} posted after it ended: ${at}`)
    if (!live(w).some(i => i.id === item.id)) assert.ok(!kept.includes(`"${item.id}"`), `4: ${item.id} ended and still stored: ${at}`)
  }
  // 8 one tap id per form until Remove; a new id after Remove
  assert.equal(new Set(w.tapIds).size, w.tapIds.length, `8: a tap id reused: ${at}`)
  // 9 the choices only while the form is open; the failed-tap line only under choices a failed tap gave back
  if (w.state.requests.q1?.answer?.form) {
    const choice = choicesOf(w.state, 'q1', { me: ME })
    const ask = askLook('q1', w.state, { live: live(w), ended: ended(w) }, !!choice?.tappable)
    if (ask?.buttons.includes('choices')) assert.ok(formOpen(w.state, 'q1'), `9: choices on an answered form: ${at}`)
    if (ask?.line === 'tapFailed') {
      assert.ok(ask.buttons.includes('choices') && tapFailedOf(w.state, 'q1'), `9: the failed-tap line without its cause: ${at}`)
    }
  }
}

async function idempotent(w, path) {
  const snap = () => JSON.stringify([live(w).map(({ mark, ...i }) => i), ended(w).map(({ mark, ...i }) => i)])
  const before = snap()
  const changes = w.changes
  w.box.observe(w.state)
  w.box.observe(fold(w.frames))
  await w.clock.settle()
  assert.equal(snap(), before, `5: the same stream again moved an item: ${w.kind}/${w.start}: ${path.join(' ')}`)
  assert.equal(w.changes, changes, `5: a change was drawn: ${path.join(' ')}`)
}

// ends kept in memory only (REVIEW 2.2): already, gone; Remove of a request the stream still holds (B3 adopts it again
// after a reload); a Stop's, a decision's or (B5-OUT2 F2) a tap's 2xx (the disabled Stop, the disabled buttons or "Sent" until
// the stream shows it)
const memoryOnly = i => ['already', 'gone', 'person'].includes(i.end) || (i.end === 'ended' && ['stop', 'decide', 'tap'].includes(i.kind))

async function reloadEqual(w, path) {
  if (w.srv.pending) return
  const storage = memoryStorage({ ...(w.storage.getItem(KEY) ? { [KEY]: w.storage.getItem(KEY) } : {}) })
  const clock = walkClock()
  clock.set(w.clock.now())
  // the reloaded screen is read, not run: its first post would spend the budget the current screen still has to spend
  const other = createOutbox({ backend: { request: never }, cid: 'c1', storage, sleep: clock.sleep, now: clock.now, online: never,
    offline: () => true, budget: WALK })
  other.observe(w.state)
  // "Waiting for the reply" with no button is what the stream draws for a waiting request with no item too
  const drawn = l => (l?.line === 'waitingReply' && !l.buttons.length ? 'none' : lookSig(l))
  const looks = list => list.filter(i => !memoryOnly(i)).map(i => [i.id, drawn(lookOf(i, w.state))])
    .filter(([, s]) => s !== 'none').sort()
  // memory-only ends (REVIEW 2.2): already, gone, and Remove of a request the stream still holds (B3 adopts it again)
  const memory = ended(w).some(memoryOnly)
  const here = looks([...live(w), ...ended(w)])
  const there = looks([...other.items(), ...other.ended()])
  other.stop()
  if (!memory) assert.deepEqual(there, here, `7: a reload draws otherwise: ${w.kind}/${w.start}: ${path.join(' ')}`)
}

function keyOf(w) {
  const norm = (k, v) => (/seq$|Seq$/.test(k) ? (v ? 1 : 0) : k === 'mark' ? undefined : v)
  const items = live(w).map(i => ({ ...i, nextAt: i.nextAt - w.clock.now(), mark: undefined }))
  let key = JSON.stringify([items, ended(w).map(i => [i.id, i.end]), w.state.requests, w.state.work, w.state.approvals, !!w.srv.pending,
    w.storage.getItem(KEY), w.reloads, w.tapIds.length], norm)
  w.tapIds.forEach((id, n) => { key = key.split(id).join(`T${n}`) })      // a tap id is new on every replay: its place counts
  return key
}

async function replayPath(kind, start, path) {
  const w = await world(kind, start)
  for (const symbol of path) {
    const got = await play(w, symbol)
    if (got === false) { w.box.stop(); return null }
  }
  return w
}

const finalSig = w => JSON.stringify([...live(w), ...ended(w).filter(i => i.end === 'person')].map(i => [i.kind, lookSig(lookOf(i, w.state)), lookOf(i, w.state)?.anchor || '-']).sort())

async function walk(kind, start, stats) {
  const seen = new Map()
  const stack = [[]]
  const symbols = alphabet(kind)
  const previousNodes = stats.nodes
  let reachable = 1
  const sigs = stats.looks
  while (stack.length) {
    const path = stack.pop()
    const w = await replayPath(kind, start, path)
    assert.ok(w, `a reachable path failed to replay: ${kind}/${start}: ${path.join(' ')}`)
    try {
      await checkState(w, path, stats)
      for (const item of [...live(w), ...ended(w)]) {
        const l = lookOf(item, w.state)
        const sig = `${kind} ${item.status} ${l?.anchor || '-'} ${lookSig(l)} ${l?.askView || '-'}`
        if (!sigs.has(sig) && item.status !== 'removed') sigs.set(sig, { item: { ...item }, frames: [...w.frames] })
        else if (!sigs.has(sig)) sigs.set(sig, null)
      }
      const key = keyOf(w)
      const was = seen.get(key)
      if (was !== undefined && was <= path.length) { stats.merged += 1; continue }
      seen.set(key, path.length)
      stats.deepest = Math.max(stats.deepest, path.length)
      if (path.length >= DEPTH) continue
      // Do not rebuild a world just to reject a symbol that cannot happen at this prefix.
      const item = mine(w)
      const id = currentId(w)
      const children = symbols.filter(symbol => canPlay(w, symbol, item, id))
      reachable += children.length
      for (const symbol of children) stack.push([...path, symbol])
      // 6 order independence: an answer and a stream fact in either order end the same
      if (path.length < DIAMOND_DEPTH && isHeld(item)) {
        const answers = [...new Map(rowsOf(KINDS[kind].route).map(r => [r.event, httpSymbol(r)])).values()]
        for (const a of answers) {
          for (const f of FACTS[kind].filter(x => !['keepalive', 'replay'].includes(x))) {
            const one = await replayPath(kind, start, [...path, a, f])
            const two = await replayPath(kind, start, [...path, f, a])
            if (one && two) {
              const [x, y] = [finalSig(one), finalSig(two)]
              stats.diamonds += 1
              assert.equal(x, y, `6: ${a} then ${f} differs from ${f} then ${a}: ${kind}/${start}: ${path.join(' ')}`)
            }
            if (one) one.box.stop()
            if (two) two.box.stop()
          }
        }
      }
    } finally { w.box.stop() }
  }
  assert.equal(stats.nodes - previousNodes, reachable, `every reachable path was checked: ${kind}/${start}`)
}

async function checkState(w, path, stats) {
  check(w, path)
  await idempotent(w, path)
  await reloadEqual(w, path)
  stats.nodes += 1
}

// Coverage imports the same declaration without scheduling a second walk.
export function walkPartition(url, test, kinds, start) {
  if (!new URL(url).searchParams.has('coverage')) walkTests(test, kinds, start)
  return { kinds, start }
}

/** Register from the entry file so Node attributes each test duration to its partition. */
function walkTests(test, kinds, onlyStart) {
const LOOKS = new Map()
for (const kind of kinds) {
  test(`the walk of a ${kind}: every sequence to depth ${DEPTH} from ${onlyStart || 'every start'}, eight checks after every step`, async (t) => {
    if (onlyStart !== undefined && !STARTS[kind].includes(onlyStart)) {
      throw new Error(`unknown ${kind} walk start: ${onlyStart}`)
    }
    for (const start of onlyStart === undefined ? STARTS[kind] : [onlyStart]) {
      const stats = { nodes: 0, merged: 0, deepest: 0, diamonds: 0, looks: LOOKS }
      await walk(kind, start, stats)
      // Stored waiting messages now have two distinct histories. Exercise both
      // a lost HTTP reply and an explicit refusal saved before the scheduled resend.
      if (start === 'storedWaiting' && ['message', 'retry'].includes(kind)) {
        await walk(kind, 'storedPreflight', stats)
      }
      assert.ok(stats.nodes > 10, `${kind}/${start}: the walk ran`)
      if (DEPTH === 5) {
        const minimum = MINIMUM_STEPS[kind]?.[start] ?? 0
        assert.ok(stats.nodes >= minimum, `${kind}/${start}: checked ${stats.nodes} paths, expected at least ${minimum}`)
      }
      t.diagnostic(`${kind}/${start}: ${stats.nodes} steps checked, ${stats.merged} merged into a state already walked, deepest ${stats.deepest}, ${stats.diamonds} order pairs`)
    }
  })
}

test('the column draws exactly the look the walk reached: one example of every look of a held or failed item', async (t) => {
  let drawn = 0
  for (const [sig, example] of LOOKS) {
    if (!example) continue
    const { item, frames } = example
    if (!['waiting', 'sent', 'failed'].includes(item.status)) continue
    const folded = frames.reduce((x, f) => reduce(x, f).state, initialState())
    const look = lookOf(item, folded)
    const storage = memoryStorage({ [KEY]: JSON.stringify([item]) })
    const s = await chatScreen({ storage, onPost: () => 'hang', onStop: () => 'hang', onDecide: () => 'hang' })
    try {
      await s.push(frames)
      const ui = s.ui
      const count = id => byTestId(ui, id).length
      const retry = count('chat2-resend')
      const remove = count('chat2-discard')
      assert.equal(retry, look?.buttons.includes('retry') ? 1 : 0, `Retry: ${sig}`)
      assert.equal(remove, look?.buttons.includes('remove') ? 1 : 0, `Remove: ${sig}`)
      if (item.kind === 'stop') {
        assert.equal(count('chat2-stop-failed'), look?.line === 'stopFailed' ? 1 : 0, sig)
        // a Stop on its way is its Stop disabled (never a word of its own); once the answer ended there is no Stop
        const stops = look?.buttons.includes('stop') ? 1 : 0
        assert.equal(count('chat2-stop'), stops, sig)
        if (stops) assert.equal(!!byTestId(ui, 'chat2-stop')[0]?.props.disabled, !!look?.disabled, sig)
      }
      if (item.kind === 'decide') {
        assert.equal(count('chat2-decide-failed'), look?.line === 'decideFailed' ? 1 : 0, sig)
        assert.equal(!!byTestId(ui, 'chat2-approve')[0]?.props.disabled, !!look?.disabled, sig)
      }
      if (item.kind === 'tap' && look?.anchor === 'ask') {
        const id = { sending: 'chat2-choice-sending', choiceSent: 'chat2-choice-sent', notSent: 'chat2-choice-failed', noReply: 'chat2-choice-failed' }[look.line]
        assert.equal(count(id), 1, `the ask line: ${sig}`)
      }
      if (look?.anchor === 'outbox') assert.equal(count('chat2-outbox'), 1, sig)
      drawn += 1
    } finally { await s.unmount() }
  }
  assert.ok(drawn > 0, 'the walk must reach a held or failed look to render')
  if (!onlyStart || onlyStart === 'new') assert.ok(drawn >= 15, `looks drawn ${drawn}`)
  t.diagnostic(`looks reached ${LOOKS.size}, drawn in the column ${drawn}`)
})
}
