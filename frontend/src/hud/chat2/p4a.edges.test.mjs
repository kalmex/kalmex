// B5 P4a, the conversation screen: fix round 1 of its independent check (checks/verify-b5-p4a/VERIFY.md M2, M3,
// L1 to L5, L7, X17). Each case was written first against the code that had the fault and failed there. The reducer
// cases run on requestState.js; the screen cases render the real ChatColumn over a fake stream (deliveryFakes.mjs).
// Every event comes from the one contract-valid fake (eventFakes.mjs); frames out of the contract are built by hand
// only where the case is about such a frame.
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import React from 'react'
import { act, create } from 'react-test-renderer'
import * as S from './requestState.js'
import { followChat } from './requestStream.js'
import { byTestId, feed, loadColumn, memoryStorage, routeAnswer, shown, testClock } from './deliveryFakes.mjs'
import { LEGACY_ROUTING, ev, received, routing, words, workWords } from './eventFakes.mjs'
import { problems } from './frameContract.mjs'
import { observeReplay } from '../orb/replaySignal.js'
import { signalFromChat } from '../orb/chatSignal.js'
import { orbPhase } from '../orb/orbPhase.js'
import { ORB_WORDS, orbWord } from '../orb/orbWords.js'

const ME = 'p1'
const fold = (frames, s = S.initialState()) => frames.reduce((x, f) => S.reduce(x, f).state, s)
const answer = (seq, rid, kind, text, extra = {}) => ev(seq, 'answer.committed', rid, { kind, text, text_chars: text.length,
  notes: [], links: [], outputs: [], option: '', cost_usd: null, ...extra })
const confirmForm = (rid, labels) => ({ form_id: rid, title: 'Confirm', for_tool: null, work_item_id: 'w1', purpose: 'confirm',
  action: 'stop', fields: [{ key: 'confirm', kind: 'choice', required: true, options: labels }] })
const workCreated = (seq, rid, title = 'Solar tenders') => ev(seq, 'work.created', rid, { work_item_id: 'w1', kind: 'long', title, executor: 'worker', budget_usd: 2 })
const workState = (seq, rid, state, stopping = false) => ev(seq, 'work.state', rid, { work_item_id: 'w1', state, stopping, reason_code: null, spent_usd: 0, budget_usd: 2, executor: 'worker' })
const working = (rid = 'q1') => [received(1, rid, 'Find tenders'), ev(2, 'request.outcome', rid, { outcome: 'delegate', routing: routing() }),
  ev(3, 'ack.committed', rid, { text: 'On it.' }), workCreated(4, rid), ev(5, 'request.state', rid, { state: 'working' }), workState(6, rid, 'running')]
const ask = (rid = 'q1', seq = 1) => [received(seq, rid, 'Stop it'), ev(seq + 1, 'request.outcome', rid, { outcome: 'ask', routing: routing('conversation_fixed', { tainted: true }) }),
  answer(seq + 2, rid, 'ask', 'This came from text Kalmex read. Tap to stop it.', { form: confirmForm(rid, ['Stop Solar tenders']) })]

// ------------------------------------------------------------------ the reducer

test('M2: form.answered naming a running or a failed request keeps its view; Stop and Retry stay', () => {
  const run = fold([...working(), ev(7, 'form.answered', 'q9', { form_request_id: 'q1', by_request_id: 'q9' })])
  assert.equal(S.viewOf(run, 'q1', { me: ME }), 'working')
  assert.equal(S.workStoppable(run.work[run.requests.q1.workItemId]), true)
  const failed = fold([received(1, 'q1', 'Hi'), ev(2, 'request.state', 'q1', { state: 'failed', failure: { plain_key: 'failed' } }),
    ev(3, 'form.answered', 'q9', { form_request_id: 'q1', by_request_id: 'q9' })])
  assert.equal(S.viewOf(failed, 'q1', { me: ME }), 'failed')
  // it still ends the open choice ask it names
  const asked = fold([...ask(), ev(4, 'form.answered', 'q9', { form_request_id: 'q1', by_request_id: 'q9' })])
  assert.equal(S.viewOf(asked, 'q1', { me: ME, tapped: new Set(['q1']) }), 'answered')
})

test('L3: a second answer.committed at a higher seq never replaces the first', () => {
  const s = fold([received(1, 'q1', 'Hi'), answer(2, 'q1', 'answer', 'First.'), answer(5, 'q1', 'answer', 'Second.')])
  assert.equal(s.requests.q1.answer.text, 'First.')
  assert.equal(s.requests.q1.answerSeq, 2)
  assert.equal(s.cursor, 5)
})

test('L3: the work\'s words are never drawn before the work runs (waiting, words, decided)', () => {
  for (const pre of [[received(1, 'q1', 'Hi')], [received(1, 'q1', 'Hi'), words('q1', 0, 'Hel')],
    [received(1, 'q1', 'Hi'), ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: routing() })]]) {
    const s0 = fold(pre)
    const s = fold([workWords('q1', 0, 'Found 3')], s0)
    assert.deepEqual(s, s0)
  }
  assert.equal(fold([workWords('q1', 0, 'Found 3')], fold(working())).live.q1.text, 'Found 3')
})

test('L1: characters are counted as the database counts them (code points)', () => {
  const title = 'x'.repeat(79) + '\u{1F600}'          // 80 characters, 81 UTF-16 units
  assert.equal(title.length, 81)
  const created = workCreated(4, 'q1', title)
  assert.deepEqual(problems(created, 'receiver'), [], 'the JS contract reader')
  const s = fold([...working().slice(0, 3), created])
  assert.equal(s.ignored, 0)
  assert.equal(s.work.w1.title, title)
  const tooLong = { ...created, seq: 5, data: { ...created.data, title: title + 'x' } }   // 81 characters: out on purpose
  assert.notDeepEqual(problems(tooLong, 'receiver'), [])
  assert.equal(fold([tooLong], s).ignored, 1)
  // a text frame of 100,001 emoji is 100,001 characters: in the contract
  const emoji = '\u{1F600}'.repeat(100001)
  const s2 = fold([received(1, 'q1', 'Hi'), { type: 'text', request_id: 'q1', part: 'answer', by: 'conversation', at: 0, text: emoji, attempt: 1, generation: 1 }])
  assert.equal(s2.ignored, 0)
  assert.equal(s2.live.q1.text, emoji)
})

test('L2 (D21): a text frame over 200,000 characters is counted and closes those words; no reconnect loop', { timeout: 30000 }, async () => {
  const long = 'x'.repeat(S.MAX_TEXT + 1)
  const frames = [{ type: 'ready', after: 0 }, received(1, 'q1', 'Write a book'), words('q1', 0, 'Once'),
    { type: 'text', request_id: 'q1', part: 'answer', by: 'conversation', at: 0, text: long, attempt: 1, generation: 1 },
    { type: 'text', request_id: 'q1', part: 'answer', by: 'conversation', at: S.MAX_TEXT + 1, text: 'y', attempt: 1, generation: 1 }]
  const done = [ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }), answer(3, 'q1', 'answer', long + 'y'),
    ev(4, 'request.state', 'q1', { state: 'answered' })]
  let calls = 0
  let release
  const finished = new Promise(r => { release = r })
  let reading
  const nextRead = new Promise(r => { reading = r })
  const body = (list, hold, signal) => {
    const bytes = new TextEncoder().encode(list.map(f => `data: ${JSON.stringify(f)}\n\n`).join(''))
    let sent = false
    return { ok: true, status: 200, body: { getReader: () => ({ read: () => {
      if (!sent) { sent = true; return Promise.resolve({ value: bytes, done: false }) }
      reading()
      if (hold) return new Promise((_, reject) => signal.addEventListener('abort', () => reject(new Error('aborted'))))
      return Promise.resolve({ value: undefined, done: true })
    } }) } }
  }
  const backend = { request: async (path, init) => { calls += 1; return body(calls === 1 ? [...frames, ...done] : [{ type: 'ready', after: 4 }], true, init.signal) } }
  let state = S.initialState()
  const stop = followChat({ backend, cid: 'c1', getState: () => state, setState: (s) => { state = s; if (s.cursor >= 4) release() },
    sleep: () => Promise.resolve(), online: () => new Promise(() => {}) })
  try {
    await Promise.all([finished, nextRead])
  } finally {
    stop()
  }
  assert.equal(calls, 1, 'the stream was never asked again')
  assert.equal(state.ignored, 1)
  assert.equal(state.live.q1, undefined)
  assert.equal(state.requests.q1.answer.text, long + 'y', 'the committed answer is drawn later')
  assert.equal(S.viewOf(state, 'q1', { me: ME }), 'answered')
})

test('X17 (D24): the live legacy writer\'s outcome (reason old_runtime) is applied, with no dot', () => {
  const s = fold([received(1, 'q1', 'Hi'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: { ...LEGACY_ROUTING } })])
  assert.equal(s.ignored, 0)
  assert.equal(S.viewOf(s, 'q1', { me: ME }), 'decided')
  const end = fold([answer(3, 'q1', 'answer', 'Hello there.')], s)
  assert.equal(S.whyOf(end.requests.q1), null)
  // a sender may never send it (P3a)
  assert.notDeepEqual(problems(ev(2, 'request.outcome', 'q1', { outcome: 'answer', basis: null, routing: routing('old_runtime') }), 'sender'), [])
})

test('L7: a drop never turns the orb\'s writing off while words are being written; between attempts it reads, never stands by', () => {
  const word = (s) => orbWord(k => k, orbPhase({ chat: signalFromChat(s), now: 1 }))
  const observe = observeReplay()
  let s = S.initialState()
  const step = (f) => { s = S.reduce(s, f).state; observe(s, f, 1) }
  step({ type: 'ready', after: 0 })
  step(received(1, 'q1', 'Hi'))
  step(words('q1', 0, 'Old words'))
  step(words('q1', 0, 'Newer words', { generation: 2 }))
  assert.equal(word(s), ORB_WORDS.writing)
  step({ type: 'drop', request_id: 'q1', part: 'answer', attempt: 1, generation: 1, drop: true })   // older than shown
  assert.equal(word(s), ORB_WORDS.writing, 'a drop of older words keeps writing')
  step({ type: 'drop', request_id: 'q1', part: 'answer', attempt: 1, generation: 2, drop: true })   // the shown words go
  assert.equal(word(s), ORB_WORDS.reading, 'between attempts the orb reads')
  assert.notEqual(word(s), ORB_WORDS.idle)
  step(words('q1', 0, 'Retry words', { attempt: 2, generation: 2 }))
  assert.equal(word(s), ORB_WORDS.writing)
})

// ------------------------------------------------------------------ the screen

const OPEN = []
afterEach(async () => { while (OPEN.length) { const ui = OPEN.pop(); try { await act(async () => ui.unmount()) } catch { /* gone */ } } })

async function screen({ onPost = () => 202, onStop = () => 200 } = {}) {
  const clock = testClock()
  const stream = feed()
  const calls = []
  const reply = (status, body, retryAfter) => ({ status, headers: { get: (h) => (h.toLowerCase() === 'retry-after' && retryAfter ? String(retryAfter) : null) }, json: async () => body })
  const backend = {
    json: async (path) => (path === '/history/resume?compact=true' ? { thread: { id: 'c1' } } : {}),
    request: async (path, init = {}) => {
      const body = init.body ? JSON.parse(init.body) : null
      calls.push({ path, body })
      if (path.includes('/stream')) return stream.response(init.signal)
      if (path.endsWith('/warm')) return reply(204, null)
      if (path.includes('/stop')) return reply(onStop(), {})
      const got = onPost(body)
      const { status, retryAfter } = typeof got === 'number' ? { status: got } : got
      return reply(status, status === 409 ? { detail: 'already_answered' } : routeAnswer(body && body.id), retryAfter)
    },
  }
  stream.push([{ type: 'ready', after: 0 }])
  const ChatColumn = await loadColumn(memoryStorage())
  const delivery = { sleep: clock.sleep, now: clock.now, storage: null, online: () => new Promise(() => {}), offline: () => false }
  let ui
  await act(async () => { ui = create(React.createElement(ChatColumn, { backend, delivery, me: ME })) })
  OPEN.push(ui)
  await act(async () => clock.settle())
  const push = (frames) => act(async () => { stream.push(frames); await clock.settle() })
  return { ui, clock, calls, push }
}
const hostParent = (node) => { let n = node.parent; while (n && typeof n.type !== 'string') n = n.parent; return n }

test('M3: the dot keeps its small size in the reply foot row (the approved price dot), under the answer and under the ack', async () => {
  const { ui, push } = await screen()
  await push([received(1, 'q1', 'Hi'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }), answer(3, 'q1', 'answer', 'Hello.'),
    received(4, 'q2', 'Find tenders', { request_seq: 2 }), ev(5, 'request.outcome', 'q2', { outcome: 'delegate', routing: routing('stepped_up_rule') }),
    ev(6, 'ack.committed', 'q2', { text: 'On it.', reply_to_seq: 2 })])
  const dots = byTestId(ui, 'chat2-why')
  assert.equal(dots.length, 2)
  // chat screen slice 1: the dot is the approved 44px price dot (.chat-cost-dot), in the reply's foot row (a flex row,
  // never a Stack that stretches it); its words open in its popover. S28 - CHAT-EXCHANGE-WINDOW: the foot row is the
  // exchange window's foot (the kit's .k-exchange__foot, a flex row in kit.css)
  for (const dot of dots) {
    assert.equal(dot.props.className, 'chat-cost-dot')
    const foot = ui.root.findAll(n => n.type === 'footer' && n.props.className === 'k-exchange__foot' && n.findAll(x => x === dot).length)
    assert.equal(foot.length, 1, 'the dot sits in its reply foot')
  }
  await act(async () => dots[0].props.onClick())
  const why = byTestId(ui, 'chat2-why-text')
  assert.equal(why.length, 1)
  const pops = ui.root.findAll(n => n.props && n.props['data-kit'] === 'Popover')
  assert.ok(pops.length === 1 && pops[0].findAll(x => x === why[0]).length === 1, 'the why words are in the popover of the dot')
})

test('X17 on the screen: a legacy answer is drawn with no dot', async () => {
  const { ui, push } = await screen()
  await push([received(1, 'q1', 'Hi'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: { ...LEGACY_ROUTING } }),
    answer(3, 'q1', 'answer', 'Hello there.', { option: 'model-x', cost_usd: 0.0012 }), ev(4, 'request.state', 'q1', { state: 'answered' })])
  assert.ok(shown(ui).includes('Hello there.'))
  assert.equal(byTestId(ui, 'chat2-why').length, 0)
  assert.equal(byTestId(ui, 'chat2-request')[0].props['data-view'], 'answered')
})

test('L3 (C8, X2): a tap answered 409 ends as "Already answered." with no failure line; a double tap posts once', async () => {
  const { ui, calls, push, clock } = await screen({ onPost: (b) => (b.origin === 'form' ? 409 : 202) })
  await push(ask())
  const button = byTestId(ui, 'chat2-choice')[0]
  await act(async () => { button.props.onClick(); button.props.onClick(); await clock.settle() })
  await act(async () => clock.pass(5000))
  const taps = calls.filter(c => c.body?.origin === 'form')
  assert.equal(taps.length, 1, 'one post')
  assert.equal(byTestId(ui, 'chat2-already-answered').length, 1)
  assert.equal(byTestId(ui, 'chat2-undelivered').length, 0)
  assert.equal(byTestId(ui, 'chat2-choice').length, 0)
  assert.equal(byTestId(ui, 'chat2-request').find(r => r.props['data-request-id'] === 'q1').props['data-view'], 'answered')
})

test('L5 (D22): "Sent" only once the tap is posted; held behind a busy message it says "Sending"', async () => {
  let busy = true
  const { ui, calls, push, clock } = await screen({ onPost: (b) => (b.origin !== 'form' && busy ? { status: 429, retryAfter: 30 } : 202) })
  await push(ask())
  // a message the server refuses as busy is held in the outbox ahead of the tap
  const input = byTestId(ui, 'chat2-input')[0]
  await act(async () => input.props.onChange({ target: { value: 'And another thing' } }))
  await act(async () => { byTestId(ui, 'chat2-send')[0].props.onClick({}); await clock.settle() })
  assert.equal(calls.filter(c => c.path.endsWith('/requests')).length, 1, 'the message was posted and refused as busy')
  await act(async () => { byTestId(ui, 'chat2-choice')[0].props.onClick(); await clock.settle() })
  const formPosts = () => calls.filter(c => c.body?.origin === 'form').length
  assert.equal(formPosts(), 0, 'the tap waits behind the held message (B3 order)')
  assert.equal(byTestId(ui, 'chat2-choice-sent').length, 0, 'never "Sent" before the post')
  assert.equal(byTestId(ui, 'chat2-choice-sending').length, 1)
  assert.equal(byTestId(ui, 'chat2-choice').length, 0, 'no second tap')
  busy = false
  await act(async () => clock.pass(31000))
  assert.equal(formPosts(), 1)
  assert.equal(byTestId(ui, 'chat2-choice-sending').length, 0)
  assert.equal(byTestId(ui, 'chat2-choice-sent').length, 1)
  assert.equal(byTestId(ui, 'chat2-request').find(r => r.props['data-request-id'] === 'q1').props['data-view'], 'tapped')
})
