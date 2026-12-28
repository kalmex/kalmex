// B5-OUT1, one outgoing item, in the real column (react-test-renderer over a fake stream and server, a clock the test
// moves): the acceptance tests O-T3 to O-T19 of the outbox design review (checks b5-outbox-review REVIEW.md 4.1), the
// scenarios of the three checks of P4a (4.4, A1 to A37), the plants the third check missed (K5, K6, K10) and the three
// bugs the review found by reading (Retry twice sent two retries; Retry on a tap's failed request resent its label as a
// typed message; a decision answered 409 already_decided said "not saved").
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { BUDGET } from './requestStream.js'
import { OUTBOX_PREFIX } from '../../lib/keptOutbox.js'
import { byTestId, chatScreen, feed, memoryStorage, reply, routeAnswer, shown, testClock } from './deliveryFakes.mjs'
import { ev, received, routing, words } from './eventFakes.mjs'

const EN = { ...JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8')),
  ...JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8')) }
const KEY = `${OUTBOX_PREFIX}c1`
const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen(options = {}) {
  const s = await chatScreen(options)
  OPEN.push(s)
  return s
}

// ------------------------------------------------------------------ the stream's events

const form = (id, options = ['Stop Solar tenders', 'Not now']) => ({ form_id: id, title: 'Confirm', for_tool: null, work_item_id: 'w1',
  purpose: 'confirm', action: 'stop', fields: [{ key: 'confirm', kind: 'choice', required: true, options }] })
const answer = (seq, rid, kind, text, extra = {}) => ev(seq, 'answer.committed', rid, { kind, text, text_chars: text.length,
  notes: [], links: [], outputs: [], option: '', cost_usd: null, ...extra })
const ASK = [received(1, 'q1', 'Stop it'), ev(2, 'request.outcome', 'q1', { outcome: 'ask', routing: routing('conversation_fixed', { tainted: true }) }),
  answer(3, 'q1', 'ask', 'Tap to stop it.', { form: form('q1') })]
const tapRecv = (seq, id, extra = {}) => received(seq, id, 'Stop Solar tenders', { origin: 'form', origin_ref: 'q1', ...extra })
const answered = (seq, by) => ev(seq, 'form.answered', by, { form_request_id: 'q1', by_request_id: by })
const failedState = (seq, rid) => ev(seq, 'request.state', rid, { state: 'failed', failure: { plain_key: 'failed' } })
const outcomeOf = (seq, rid) => [ev(seq, 'request.outcome', rid, { outcome: 'answer', routing: routing() }), answer(seq + 1, rid, 'answer', 'Done.'),
  ev(seq + 2, 'request.state', rid, { state: 'answered' })]
const WORK = [received(1, 'q1', 'Find tenders'), ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: routing() }),
  ev(3, 'ack.committed', 'q1', { text: 'On it.' }), ev(4, 'work.created', 'q1', { work_item_id: 'w1', title: 'Solar tenders' }),
  ev(5, 'request.state', 'q1', { state: 'working' }), ev(6, 'work.state', 'q1', { work_item_id: 'w1', state: 'running' })]
const WRITING = [received(1, 'q1', 'Write me a story'), words('q1', 0, 'The baker opened before dawn. ')]       // an answer being written: it has the Stop

// ------------------------------------------------------------------ what the person sees

const ASK_LINES = ['chat2-choice-sending', 'chat2-choice-sent', 'chat2-choice-failed', 'chat2-already-answered', 'chat2-tap-gone']
const hostIds = (node) => { const ids = []; for (let n = node.parent; n; n = n.parent) if (typeof n.type === 'string' && n.props['data-testid']) ids.push([n.props['data-testid'], n.props['data-request-id']]); return ids }
/** Where a node is drawn: `ask` (under the ask q1), `outbox`, or `row:<id>`. */
function placeOf(node) {
  const ids = hostIds(node)
  if (ids.some(([id, rid]) => id === 'chat2-answer' && rid === 'q1')) return 'ask'
  if (ids.some(([id]) => id === 'chat2-outbox')) return 'outbox'
  const row = ids.find(([id]) => id === 'chat2-request')
  return row ? `row:${row[1]}` : 'none'
}
function look(s) {
  const ui = s.ui
  const q1 = byTestId(ui, 'chat2-request').find(r => r.props['data-request-id'] === 'q1')
  return {
    line: ASK_LINES.filter(id => byTestId(ui, id).length),
    view: q1?.props['data-view'],
    choices: byTestId(ui, 'chat2-choice').length,
    retry: [...byTestId(ui, 'chat2-resend'), ...byTestId(ui, 'chat2-retry')].map(placeOf),
    remove: byTestId(ui, 'chat2-discard').map(placeOf),
    waiting: byTestId(ui, 'chat2-waiting').map(placeOf),
    noReply: byTestId(ui, 'chat2-undelivered').map(placeOf),
  }
}
const tapIt = (s, i = 0) => s.click('chat2-choice', i)
const stored = (storage) => JSON.parse(storage.getItem(KEY) || '[]')
const sentShown = (s) => byTestId(s.ui, 'chat2-choice-sent').length > 0

// ------------------------------------------------------------------ O-T3 one control, one place

test('O-T3 (P5): a failed tap draws Retry and Remove once, under the ask; once witnessed, once, on its own row', async () => {
  const s = await screen({ onPost: (b) => (b.origin === 'form' ? 500 : 202) })
  await s.push(ASK)
  await tapIt(s)
  await s.pass(BUDGET.lifeMs)
  assert.deepEqual([look(s).retry, look(s).remove], [['ask'], ['ask']])
  const id = s.posts('form')[0].body.id
  await s.push([tapRecv(10, id)])
  assert.deepEqual([look(s).retry, look(s).remove], [[`row:${id}`], [`row:${id}`]])
  assert.equal(byTestId(s.ui, 'chat2-choice-failed').length, 0)
})

// ------------------------------------------------------------------ O-T4 "Sent" only after a 2xx or witnessed

test('O-T4: "Sent" never while waiting, only after the route\'s 2xx; never after Remove before witnessed', async () => {
  let answerWith = 503
  const s = await screen({ onPost: (b) => (b.origin === 'form' ? answerWith : 202) })
  await s.push(ASK)
  await tapIt(s)
  for (let i = 0; i < 5; i += 1) { await s.pass(3000); assert.equal(sentShown(s), false) }
  assert.deepEqual(look(s).line, ['chat2-choice-sending'])
  assert.deepEqual(look(s).remove, ['ask'], 'Q3: a tap still sending has Remove')
  await s.click('chat2-discard')
  assert.equal(sentShown(s), false)
  assert.equal(look(s).choices, 2, 'the choices are back')
  answerWith = { status: 200, body: { request_id: 'someone-else', writer: 'started' } }
  await tapIt(s)
  await s.pass(3000)
  assert.equal(sentShown(s), false, 'a 2xx that is not the route\'s answer for this id is not "Sent"')
  answerWith = 202
  await s.pass(10000)
  assert.equal(sentShown(s), true)
})

// ------------------------------------------------------------------ O-T5, O-T6, O-T7 (the plants check 3 missed)

test('O-T5 (K5, A25): every post of a tap drops, the stream shows its request.received: never "Not sent"; its row waits', async () => {
  const s = await screen({ onPost: (b) => (b.origin === 'form' ? 'drop' : 202) })
  await s.push(ASK)
  await tapIt(s)
  const id = s.posts('form')[0].body.id
  await s.push([tapRecv(10, id)])
  for (let i = 0; i < 6; i += 1) {
    await s.pass(5000)
    assert.doesNotMatch(shown(s.ui), /Not sent/)
  }
  assert.deepEqual(look(s).waiting, [`row:${id}`])
  assert.deepEqual(look(s).line, ['chat2-choice-sent'], 'the ask: "Sent" (text only) while its form is not answered')
  assert.deepEqual([look(s).retry, look(s).remove], [[], []])
})

test('O-T6 (K6, A11, A26): a tap waiting with the network down while another request answers its form: superseded, gone from storage, no post after, never "Sent"', async () => {
  const storage = memoryStorage()
  const s = await screen({ storage, onPost: (b) => (b.origin === 'form' ? 'drop' : 202) })
  await s.push(ASK)
  await tapIt(s)
  assert.equal(stored(storage).length, 1)
  await s.push([tapRecv(10, 'y1', { author_id: 'p2' }), answered(11, 'y1')])
  const posts = s.posts('form').length
  await s.pass(BUDGET.lifeMs)
  assert.equal(s.posts('form').length, posts, 'no post after')
  assert.deepEqual(stored(storage), [])
  assert.equal(sentShown(s), false)
  assert.equal(look(s).view, 'answered')
  assert.deepEqual([look(s).retry, look(s).remove, look(s).line], [[], [], []])
})

test('O-T7 (K10, A27): a failed tap not confirmed, then its receipt: "No reply came", the controls move to its own row, once', async () => {
  const s = await screen({ onPost: (b) => (b.origin === 'form' ? 500 : 202) })
  await s.push(ASK)
  await tapIt(s)
  await s.pass(BUDGET.lifeMs)
  assert.match(shown(s.ui), /Not sent/)
  const id = s.posts('form')[0].body.id
  await s.push([tapRecv(10, id)])
  assert.doesNotMatch(shown(s.ui), /Not sent/)
  assert.deepEqual(look(s).noReply, [`row:${id}`])
  assert.deepEqual([look(s).retry, look(s).remove], [[`row:${id}`], [`row:${id}`]])
  const posts = s.posts().length
  await s.push([{ type: 'keepalive' }])
  await s.pass(60000)
  assert.equal(s.posts().length, posts, 'failed stays failed: no post')
  assert.deepEqual(look(s).noReply, [`row:${id}`])
})

// ------------------------------------------------------------------ O-T8 the N6 orders

test('O-T8 (N6, A23): received with no form.answered, then frames, then Remove: never "Sent" next to Retry; nothing stuck', async () => {
  const s = await screen({ onPost: (b) => (b.origin === 'form' ? 500 : 202) })
  await s.push(ASK)
  await tapIt(s)
  const id = s.posts('form')[0].body.id
  await s.push([tapRecv(10, id)])
  await s.pass(BUDGET.lifeMs)
  for (let i = 0; i < 5; i += 1) {
    await s.push([{ type: 'keepalive' }])
    const l = look(s)
    assert.deepEqual(l.retry, [`row:${id}`])
    assert.ok(!l.line.includes('chat2-choice-failed'), 'never failed under the ask too')
    assert.notEqual(placeOf(byTestId(s.ui, 'chat2-choice-sent')[0] || { parent: null }), `row:${id}`)
  }
  await s.click('chat2-discard')
  assert.deepEqual([look(s).retry, look(s).remove, look(s).waiting], [[], [], []], 'after Remove: no wait line, nothing stuck')
  assert.equal(look(s).choices, 2, 'the form is not answered in the stream: the choices are a way forward')
  await s.push([failedState(12, id)])
  assert.equal(byTestId(s.ui, 'chat2-retry').length, 0, 'no Retry that sends the label as text')
  // B5-P3B-2: the tap failed on the server: the choices back with their line, not "Reply
  // in a message." (the Q1 fallback this assertion held before the tap was born whole)
  assert.equal(byTestId(s.ui, 'chat2-tap-failed').length, 1)
  assert.equal(look(s).choices, 2)
})

// ------------------------------------------------------------------ O-T9 the order of receipt and form.answered

test('O-T9 (A22): receipt and form.answered in one read, in two reads and reversed: the same final look; no Retry next to "Sent"', async () => {
  const finals = []
  for (const split of ['one', 'two', 'reversed']) {
    const s = await screen()
    await s.push(ASK)
    await tapIt(s)
    const id = s.posts('form')[0].body.id
    if (split === 'one') await s.push([tapRecv(10, id), answered(11, id)])
    if (split === 'two') { await s.push([tapRecv(10, id)]); assert.deepEqual(look(s).retry, []); await s.push([answered(11, id)]) }
    if (split === 'reversed') { await s.push([answered(10, id)]); assert.deepEqual(look(s).retry, []); await s.push([tapRecv(11, id)]) }
    finals.push(JSON.parse(JSON.stringify(look(s)).split(id).join('TAP')))
    await s.unmount()
    OPEN.pop()
  }
  assert.deepEqual(finals[1], finals[0])
  assert.deepEqual(finals[2], finals[0])
  assert.equal(finals[0].view, 'answered')
})

// ------------------------------------------------------------------ O-T10 reload

const tapStored = (extra) => ({ id: 't1', message: 'Stop Solar tenders', origin: 'form', originRef: 'q1', values: { choice: 0 },
  posts: 1, spentMs: 0, takeovers: 0, ...extra })
const RELOADS = [
  ['waiting, not shown', { status: 'waiting' }, [], { line: ['chat2-choice-sending'], view: 'confirm' }, true],
  ['waiting, received', { status: 'waiting' }, [tapRecv(10, 't1')], { waiting: ['row:t1'], view: 'tapped' }, true],
  ['sent, moved on', { status: 'sent', confirmed: true }, [tapRecv(10, 't1'), answered(11, 't1'), ...outcomeOf(12, 't1')], { view: 'answered' }, false],
  ['failed, failed in the stream', { status: 'failed', reason: 'unreachable' }, [tapRecv(10, 't1'), failedState(11, 't1')], { view: 'confirm', retry: [] }, false],
  ['any, answered by another id (L-a)', { status: 'failed', reason: 'unreachable' }, [tapRecv(10, 'y1', { author_id: 'p2' }), answered(11, 'y1')],
    { view: 'answered', line: [] }, false],
  ['sent, not shown (older than the replay)', { status: 'sent', confirmed: true }, [], { line: ['chat2-choice-sent'], view: 'tapped' }, true],
  ['failed, not shown', { status: 'failed', reason: 'unreachable' }, [], { line: ['chat2-choice-failed'], retry: ['ask'] }, true],
  ['failed, received not moved', { status: 'failed', reason: 'unreachable' }, [tapRecv(10, 't1')], { noReply: ['row:t1'], retry: ['row:t1'] }, true],
]
for (const [name, kept, frames, want, keeps] of RELOADS) {
  test(`O-T10 (A13, A21): a reload with a stored tap ${name}`, async () => {
    const storage = memoryStorage({ [KEY]: JSON.stringify([tapStored(kept)]) })
    const s = await screen({ storage, onPost: () => 'drop' })
    await s.push([...ASK, ...frames])
    const l = look(s)
    for (const [k, v] of Object.entries(want)) assert.deepEqual(l[k], v, k)
    assert.equal(stored(storage).some(i => i.id === 't1'), keeps, 'kept in storage')
  })
}

test('O-T10: the same reload after a replay from 0 (a second reader) draws the same', async () => {
  const storage = memoryStorage({ [KEY]: JSON.stringify([tapStored({ status: 'failed', reason: 'unreachable' })]) })
  const s = await screen({ storage, onPost: () => 'drop' })
  await s.push([...ASK, tapRecv(10, 't1')])
  const before = look(s)
  await s.push([...ASK, tapRecv(10, 't1')])
  assert.deepEqual(look(s), before, 'A35: a replay changes nothing')
})

// ------------------------------------------------------------------ O-T11, O-T12 the answers by reason

for (const [what, answerWith, want] of [
  ['409 already_answered', reply(409, 'already_answered'), { line: ['chat2-already-answered'], view: 'answered', retry: [] }],
  ['409 not_now', reply(409, 'not_now'), { line: ['chat2-tap-gone'], view: 'answered', retry: [] }],
  ['409 request_conflict', reply(409, 'request_conflict'), { line: ['chat2-choice-failed'], view: 'confirm', retry: ['ask'] }],
  ['409 flow_off', reply(409, 'flow_off'), { line: ['chat2-choice-failed'], view: 'confirm', retry: ['ask'] }],
  ['410', reply(410), { line: ['chat2-tap-gone'], view: 'answered', retry: [] }],
  ['404', reply(404, 'unavailable'), { line: ['chat2-tap-gone'], view: 'answered', retry: [] }],
  ['422', reply(422, 'invalid'), { line: ['chat2-choice-failed'], view: 'confirm', retry: ['ask'] }],
]) {
  test(`O-T11, O-T12 (A5, A19, A24): a tap answered ${what}`, async () => {
    const s = await screen({ onPost: (b) => (b.origin === 'form' ? answerWith : 202) })
    await s.push(ASK)
    await tapIt(s)
    const l = look(s)
    for (const [k, v] of Object.entries(want)) assert.deepEqual(l[k], v, k)
    if (want.line[0] !== 'chat2-choice-failed') assert.doesNotMatch(shown(s.ui), /Not sent|not saved/)
    else assert.match(shown(s.ui), /Not sent/)
    await s.pass(BUDGET.lifeMs)
    assert.equal(s.posts('form').length, 1, 'no post after')
  })
}

test('O-T12: 410 on a message is "Not sent" at once, never posted again', async () => {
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

// ------------------------------------------------------------------ O-T13, O-T14 the stream's failed line

test('O-T13 (A17, A28; the review\'s bug 1): Retry on a failed request pressed twice fast sends one retry', async () => {
  const s = await screen({ onPost: () => 202 })
  await s.push([received(1, 'q1', 'Find tenders'), failedState(2, 'q1')])
  const retry = byTestId(s.ui, 'chat2-retry')[0]
  const { act } = await import('react-test-renderer')
  await act(async () => { retry.props.onClick(); retry.props.onClick(); await s.clock.settle() })
  await s.pass(5000)
  assert.equal(new Set(s.posts('retry').map(p => p.body.id)).size, 1, 'one retry request')
  assert.equal(byTestId(s.ui, 'chat2-retry').length, 0, 'no second Retry while the retry is live')
})

test('O-T13 (A17): Retry of a failed tap pressed twice fast posts once, the same id', async () => {
  let fail = true
  const s = await screen({ onPost: (b) => (b.origin === 'form' && fail ? 500 : 202) })
  await s.push(ASK)
  await tapIt(s)
  await s.pass(BUDGET.lifeMs)
  const id = s.posts('form')[0].body.id
  const before = s.posts('form').length
  fail = false
  const resend = byTestId(s.ui, 'chat2-resend')[0]
  const { act } = await import('react-test-renderer')
  await act(async () => { resend.props.onClick(); resend.props.onClick(); await s.clock.settle() })
  assert.equal(s.posts('form').length, before + 1)
  assert.equal(s.posts('form').at(-1).body.id, id)
  assert.equal(sentShown(s), true)
})

test('O-T14 (A29; the review\'s bug 2): a tap\'s own request fails in the stream: no Retry that resends its label as text', async () => {
  const s = await screen()
  await s.push(ASK)
  await tapIt(s)
  const id = s.posts('form')[0].body.id
  await s.push([tapRecv(10, id), answered(11, id), failedState(12, id)])
  assert.equal(byTestId(s.ui, 'chat2-retry').length, 0)
  // B5-P3B-2: the choices back with "That choice did not go through. Choose again."
  assert.equal(byTestId(s.ui, 'chat2-tap-failed').length, 1)
  assert.match(shown(s.ui), new RegExp(EN['hud.chat2.tapFailed'].replace(/\./g, '\\.')))
  assert.equal(s.posts('retry').length, 0)
})

// ------------------------------------------------------------------ O-T15, O-T16 Stop in its own lane, stored

test('O-T15 (A30, P10): Stop pressed while a message is held by a 429 with Retry-After 60 posts at once', async () => {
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

test('O-T16 (A31): Stop with its answer lost, then a reload: the Stop stays disabled and the same Stop is posted again until the record holds the stopped answer', async () => {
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

test('row 16 (D19): a Stop that lost the race to the end shows no failure; one that failed while the answer is written says so with Stop', async () => {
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

// ------------------------------------------------------------------ O-T17 a decision in its own lane

const APPROVAL = [...WORK, ev(7, 'approval.opened', 'q1', { approval_id: 'a1', title: 'Send the offer' })]
test('O-T17 (A32, P13; the review\'s bug 3): a decision answered 409 already_decided: no "not saved"; the line ends on approval.decided', async () => {
  const s = await screen({ onDecide: () => reply(409, 'already_decided', { code: true }) })
  await s.push(APPROVAL)
  await s.click('chat2-approve')
  assert.equal(s.count('chat2-decide-failed'), 0)
  assert.doesNotMatch(shown(s.ui), /not saved/)
  assert.equal(s.count('chat2-decide-already'), 1)
  await s.push([ev(8, 'approval.decided', 'q1', { approval_id: 'a1' })])
  assert.equal(s.count('chat2-approval'), 0)
})

test('O-T17: a decision that could not be saved says so with Approve and Reject; while it is under way the buttons are disabled', async () => {
  let answerWith = 'hang'
  const s = await screen({ onDecide: () => answerWith })
  await s.push(APPROVAL)
  await s.click('chat2-approve')
  assert.ok(byTestId(s.ui, 'chat2-approve')[0].props.disabled)
  await s.click('chat2-approve')
  assert.equal(s.decides().length, 1, 'one click id while its outcome is unknown')
  answerWith = reply(409, 'failed', { code: true })
  await s.pass(BUDGET.postMs + 5000)
  assert.equal(s.count('chat2-decide-failed'), 1)
  assert.ok(!byTestId(s.ui, 'chat2-approve')[0].props.disabled)
  const first = s.decides()[0].body.click
  answerWith = { status: 200, body: { ok: true } }
  await s.click('chat2-reject')
  assert.notEqual(s.decides().at(-1).body.click, first, 'a new click id once failed')
  assert.equal(s.decides().at(-1).body.approve, false)
  assert.equal(s.count('chat2-decide-failed'), 0)
})

// ------------------------------------------------------------------ O-T18 items stored by the build before this one

for (const [kind, extra] of [['message', {}], ['retry', { origin: 'retry', originRef: 'q0' }], ['tap', { origin: 'form', originRef: 'q1', values: { choice: 0 } }]]) {
  for (const status of ['waiting', 'sent', 'failed']) {
    test(`O-T18 (P14): a ${kind} stored ${status} by the build before this one loads, draws and ends as a ${kind}`, async () => {
      const id = `${kind}-1`
      const storage = memoryStorage({ [KEY]: JSON.stringify([{ id, message: 'Kept words', status, confirmed: status === 'sent',
        reason: status === 'failed' ? 'unreachable' : undefined, posts: 1, ...extra }]) })
      const s = await screen({ storage, onPost: () => 503 })
      await s.push(ASK)
      const body = s.posts()[0]?.body
      if (body) assert.equal(body.origin || 'person', kind === 'message' ? 'person' : kind === 'retry' ? 'retry' : 'form')
      if (kind === 'tap') assert.deepEqual(look(s).line, [{ waiting: 'chat2-choice-sending', sent: 'chat2-choice-sent', failed: 'chat2-choice-failed' }[status]])
      else {
        assert.equal(body, undefined, 'a stored attempt cannot prove that nothing started')
        assert.match(shown(s.ui), status === 'failed' ? /Not sent/ : /Sending/)
      }
      assert.ok(stored(storage).every(i => i.kind === kind), 'stored again with its kind')
      // it ends as its kind: its request moves on in the stream
      const frames = kind === 'tap' ? [tapRecv(10, id), answered(11, id), ...outcomeOf(12, id)]
        : [received(10, id, 'Kept words', kind === 'retry' ? { origin: 'retry', origin_ref: 'q0' } : {}), ...outcomeOf(11, id)]
      await s.push(frames)
      assert.deepEqual(stored(storage), [])
    })
  }
}

// ------------------------------------------------------------------ O-T19 two tabs of one chat

async function twoTabs(onPost) {
  const storage = memoryStorage()
  const clock = testClock()
  const stream = feed()
  stream.push([{ type: 'ready', after: 0 }])
  const calls = []
  const a = await screen({ storage, clock, stream, calls, onPost, ready: false })
  const b = await screen({ storage: memoryStorage(), clock, stream, calls, onPost, ready: false })
  return { a, b, storage, clock, stream, calls }
}

test('O-T19 (A3, S5): both tabs tap before either is witnessed: the first "Sent", the second "Already answered."; then both answered', async () => {
  let first = null
  const { a, b } = await twoTabs((body) => {
    if (body.origin !== 'form') return 202
    first ||= body.id
    return body.id === first ? 202 : reply(409, 'already_answered')
  })
  await a.push(ASK)
  await tapIt(a)
  await tapIt(b)
  assert.deepEqual(look(a).line, ['chat2-choice-sent'])
  assert.deepEqual(look(b).line, ['chat2-already-answered'])
  await a.push([tapRecv(10, first), answered(11, first)])
  assert.equal(look(a).view, 'answered')
  assert.equal(look(b).view, 'answered')
  assert.doesNotMatch(shown(b.ui), /Not sent|not saved/)
})

test('O-T19: A taps, B has not: B has no item and its ask goes answered on form.answered', async () => {
  const { a, b } = await twoTabs(() => 202)
  await a.push(ASK)
  await tapIt(a)
  const id = a.posts('form')[0].body.id
  assert.equal(look(b).choices, 2)
  await a.push([tapRecv(10, id), answered(11, id)])
  assert.equal(look(b).view, 'answered')
  assert.deepEqual(look(b).line, [])
})

test('O-T19: A\'s item is stored, B opens: B holds it too, both post the same id, the server keeps one request', async () => {
  const storage = memoryStorage()
  const clock = testClock()
  const stream = feed()
  stream.push([{ type: 'ready', after: 0 }])
  const calls = []
  const a = await screen({ storage, clock, stream, calls, ready: false, onPost: () => 503 })
  await a.push(ASK)
  await tapIt(a)
  const b = await screen({ storage, clock, stream, calls, ready: false, onPost: () => 503 })
  await b.pass(5000)
  assert.deepEqual(look(b).line, ['chat2-choice-sending'])
  assert.equal(new Set(calls.filter(c => c.body?.origin === 'form').map(c => c.body.id)).size, 1)
})

test('O-T19: A removes a failed tap: storage loses it; B\'s copy is ended by the stream', async () => {
  const storage = memoryStorage()
  const clock = testClock()
  const stream = feed()
  stream.push([{ type: 'ready', after: 0 }])
  const calls = []
  const a = await screen({ storage, clock, stream, calls, ready: false, onPost: () => 500, budget: { ...BUDGET, posts: 2 } })
  await a.push(ASK)
  await tapIt(a)
  const b = await screen({ storage, clock, stream, calls, ready: false, onPost: () => 500, budget: { ...BUDGET, posts: 2 } })
  await a.pass(BUDGET.lifeMs)
  await a.click('chat2-discard')
  const id = calls.find(c => c.body?.origin === 'form').body.id
  assert.ok(!stored(storage).some(i => i.id === id), 'A removed it: storage lost it')
  await a.push([tapRecv(10, 'y1', { author_id: 'p1' }), answered(11, 'y1')])
  assert.deepEqual(look(b).line, [])
  assert.deepEqual(stored(storage), [])
})

test('O-T19 (A32): A approves, B approves too: B is answered 409 already_decided: "Already decided.", never "not saved"', async () => {
  const stream = feed()
  stream.push([{ type: 'ready', after: 0 }])
  const clock = testClock()
  let decided = false
  const onDecide = () => { if (decided) return reply(409, 'already_decided', { code: true }); decided = true; return { status: 200, body: { ok: true } } }
  const a = await screen({ clock, stream, onDecide, ready: false })
  const b = await screen({ clock, stream, onDecide, ready: false })
  await a.push(APPROVAL)
  await a.click('chat2-approve')
  await b.click('chat2-approve')
  assert.equal(b.count('chat2-decide-failed'), 0)
  assert.equal(b.count('chat2-decide-already'), 1)
})

// ------------------------------------------------------------------ the three checks' scenarios (REVIEW 4.4)

test('A1 (check 1 M2, X12): a form.answered naming a request that is written or failed keeps its view, Stop and Retry', async () => {
  const s = await screen()
  await s.push([...WRITING, ev(7, 'form.answered', 'zz', { form_request_id: 'q1', by_request_id: 'zz' })])
  assert.equal(s.count('chat2-stop'), 1)
  const t = await screen()
  await t.push([received(1, 'q1', 'Hi'), failedState(2, 'q1'), ev(3, 'form.answered', 'zz', { form_request_id: 'q1', by_request_id: 'zz' })])
  assert.equal(t.count('chat2-retry'), 1)
})

test('A2 (check 1 L5): a tap behind a message held by a 429: "Sending", 0 tap posts until the message moves; then 1 post, "Sent"', async () => {
  let busy = true
  const s = await screen({ onPost: (b) => (b.origin !== 'form' && busy ? reply(429, 'busy', { retryAfter: 30 }) : 202) })
  await s.push(ASK)
  const { act } = await import('react-test-renderer')
  await act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value: 'And another thing' } }))
  await s.click('chat2-send')
  await tapIt(s)
  assert.equal(s.posts('form').length, 0)
  assert.deepEqual(look(s).line, ['chat2-choice-sending'])
  busy = false
  await s.pass(31000)
  assert.equal(s.posts('form').length, 1)
  assert.deepEqual(look(s).line, ['chat2-choice-sent'])
})

test('A4 (check 1 X18): a tapped form kept in storage over a busy outbox is stored once and posted after a reload', async () => {
  const storage = memoryStorage()
  const clock = testClock()
  const stream = feed()
  stream.push([{ type: 'ready', after: 0 }])
  const a = await screen({ storage, clock, stream, ready: false, onPost: () => reply(429, 'busy', { retryAfter: 60 }) })
  await a.push(ASK)
  await tapIt(a)
  assert.equal(stored(storage).filter(i => i.kind === 'tap').length, 1)
  await a.unmount()
  OPEN.pop()
  const b = await screen({ storage, clock, stream, ready: false, onPost: () => 202 })
  await b.pass(1000)
  assert.ok(b.posts('form').length >= 1)
  assert.deepEqual(look(b).line, ['chat2-choice-sent'])
})

test('A6 (check 2 N1, S1): every tap post a network error: never "Sent"; "Not sent" with Retry and Remove; Remove: choices back, a new id', async () => {
  const s = await screen({ onPost: (b) => (b.origin === 'form' ? 'drop' : 202) })
  await s.push(ASK)
  await tapIt(s)
  for (let at = 0; at < BUDGET.lifeMs; at += 30000) { await s.pass(30000); assert.equal(sentShown(s), false) }
  assert.deepEqual(look(s).line, ['chat2-choice-failed'])
  const first = s.posts('form')[0].body.id
  await s.click('chat2-discard')
  assert.equal(look(s).choices, 2)
  await tapIt(s)
  assert.notEqual(s.posts('form').at(-1).body.id, first)
})

test('A7 (check 2 D22b, S2): 500 sixteen times, Remove, tap: choices back, the 17th post (202) "Sent"', async () => {
  const s = await screen({ onPost: (b, n) => (b.origin === 'form' && n <= 16 ? 500 : 202) })
  await s.push(ASK)
  await tapIt(s)
  await s.pass(BUDGET.lifeMs)
  assert.equal(s.posts('form').length, 16)
  await s.click('chat2-discard')
  await tapIt(s)
  assert.equal(s.posts('form').length, 17)
  assert.deepEqual(look(s).line, ['chat2-choice-sent'])
})

test('A9, A10 (check 3 S3, S3b): a late 2xx after Remove is ignored; the old id received later leaves the new tap sending', async () => {
  const s = await screen({ onPost: (b) => (b.origin === 'form' ? 'hang' : 202) })
  await s.push(ASK)
  await tapIt(s)
  const old = s.posts('form')[0].body.id
  await s.click('chat2-discard')
  assert.equal(look(s).choices, 2)
  await s.push([tapRecv(10, old)])
  assert.equal(sentShown(s), false, 'no "Sent" for an id this screen removed')
  await tapIt(s, 1)
  await s.pass(BUDGET.postMs + 1000)     // the requests lane posts one at a time: the old post times out first
  assert.notEqual(s.posts('form').at(-1).body.id, old)
  assert.equal(s.posts('form').at(-1).body.values.choice, 1, 'A18: the other choice, its index')
  assert.deepEqual(look(s).line, ['chat2-choice-sending'])
})

test('A12 (check 3 S6b, L-a): a failed tap, then its form answered elsewhere: removed from storage, never drawn again', async () => {
  const storage = memoryStorage()
  const s = await screen({ storage, onPost: (b) => (b.origin === 'form' ? 422 : 202) })
  await s.push(ASK)
  await tapIt(s)
  assert.deepEqual(look(s).line, ['chat2-choice-failed'])
  await s.push([tapRecv(10, 'y1'), answered(11, 'y1')])
  assert.deepEqual(stored(storage), [])
  assert.deepEqual([look(s).line, look(s).retry, look(s).remove], [[], [], []])
})

test('A14 (check 3 S8): the tap\'s request in the stream before its 2xx: own row waiting, the ask "Sent"; the 2xx changes nothing', async () => {
  let release = null
  const s = await screen({ onPost: (b) => (b.origin === 'form' ? new Promise(r => { release = () => r(202) }) : 202) })
  await s.push(ASK)
  await tapIt(s)
  const id = s.posts('form')[0].body.id
  await s.push([tapRecv(10, id)])
  const before = look(s)
  assert.deepEqual([before.waiting, before.line], [[`row:${id}`], ['chat2-choice-sent']])
  if (release) release()
  await s.settle()
  assert.deepEqual(look(s), before)
})

test('A15 (check 3 S9, S10b): a 429 with Retry-After 30 keeps "Sending"; past the budget: failed with Retry and Remove', async () => {
  const s = await screen({ onPost: () => reply(429, 'busy', { retryAfter: 30 }) })
  await s.push(ASK)
  await tapIt(s)
  await s.pass(29000)
  assert.equal(s.posts('form').length, 1)
  assert.deepEqual(look(s).line, ['chat2-choice-sending'])
  await s.pass(BUDGET.lifeMs)
  assert.deepEqual([look(s).line, look(s).retry], [['chat2-choice-failed'], ['ask']])
})

test('A16 (check 3 S11): a tap behind a message that fails for good posts after it; each has its own controls at its own place', async () => {
  const s = await screen({ onPost: (b) => (b.origin === 'form' ? 202 : 422) })
  await s.push(ASK)
  const { act } = await import('react-test-renderer')
  await act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value: 'And another thing' } }))
  await s.click('chat2-send')
  await tapIt(s)
  assert.equal(s.posts('form').length, 1)
  assert.deepEqual(look(s).line, ['chat2-choice-sent'])
  assert.deepEqual([look(s).retry, look(s).remove], [['outbox'], ['outbox']])
})

test('A20 (check 3 S17, S18): a 2xx writer null removes the tap (the request ended); a foreign 200 every time is never "Sent"', async () => {
  const s = await screen({ onPost: (b) => ({ status: 202, body: routeAnswer(b.id, null) }) })
  await s.push(ASK)
  await tapIt(s)
  // B5-OUT2 F2: the server has the tap (its request ended): "Sent" until the stream answers the form, never nothing
  assert.deepEqual([look(s).line, look(s).choices], [['chat2-choice-sent'], 0])
  const t = await screen({ onPost: () => 'html' })
  await t.push(ASK)
  await tapIt(t)
  for (let i = 0; i < 20; i += 1) { await t.pass(30000); assert.equal(sentShown(t), false) }
  assert.deepEqual(look(t).line, ['chat2-choice-failed'])
})

test('A21 (check 3 S19): P3a\'s order (received and form.answered), no reply, a frame, Remove: "No reply came" once on its row; the stale failed ends the row', async () => {
  const s = await screen({ onPost: (b) => (b.origin === 'form' ? { status: 202, body: routeAnswer(b.id, 'alive') } : 202) })
  await s.push(ASK)
  await tapIt(s)
  const id = s.posts('form')[0].body.id
  await s.push([tapRecv(10, id), answered(11, id)])
  await s.pass(BUDGET.lifeMs)
  await s.push([{ type: 'keepalive' }])
  assert.deepEqual([look(s).noReply, look(s).retry], [[`row:${id}`], [`row:${id}`]])
  await s.click('chat2-discard')
  assert.deepEqual([look(s).noReply, look(s).waiting, look(s).retry], [[], [], []])
  await s.push([failedState(12, id)])
  assert.equal(s.count('chat2-tap-failed'), 1)     // B5-P3B-2 (18.54): the choices back with their line
})

test('A36: another member\'s ask in a shared chat: no button, no item, 0 posts', async () => {
  const s = await screen({ me: 'p2' })
  await s.push(ASK)
  assert.equal(look(s).choices, 0)
  assert.equal(s.posts().length, 0)
})
