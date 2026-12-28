// The one chat screen (chat screen slice 1, DESIGN Part 5 acceptance 4, 5, 6, 8, 9, 11 and 12) on the real screen
// (ChatScreen.jsx with its own runtime, react-test-renderer, fake kit and translations) over a fake stream. The browser
// journey (tools/journeys/one_chat_screen.mjs) runs the same cases against the real backend.
import test, { afterEach } from 'node:test'
import { act } from 'react-test-renderer'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { browserEnv, memoryStorage, byTestId, chatScreen, shown } from './deliveryFakes.mjs'
import { ev, received, routing, words } from './eventFakes.mjs'
import { screenSource } from './screenSource.mjs'

const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen(options = {}) {
  const s = await chatScreen(options)
  OPEN.push(s)
  return s
}
const answer = (seq, rid, kind, text, extra = {}) => ev(seq, 'answer.committed', rid, { kind, text, text_chars: text.length,
  notes: [], links: [], outputs: [], option: '', cost_usd: null, ...extra })
const hud = (s, name) => s.ui.root.findAll(n => typeof n.type === 'string' && n.props['data-hud'] === name)
const within = (node, pred) => node.findAll(n => typeof n.type === 'string' && pred(n))
const testid = (id) => (n) => n.props['data-testid'] === id

const REPORT = '## Weekly report\n\nThree things stand out:\n\n- one\n- two\n- three\n\n| Region | Orders |\n|---|---|\n| North | 128 |\n\n' +
  'The command:\n\n```\nkalmex export\n```\n\nThe **full** figures are on [the sales page](https://example.org/sales).'

test('4: ordinary talk is the person\'s line and one Kalmex block with the name dot and the committed words', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'hello'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
    answer(3, 'q1', 'answer', 'Hello there.'), ev(4, 'request.state', 'q1', { state: 'answered' })])
  const user = hud(s, 'msg-user')
  assert.equal(user.length, 1)
  assert.equal(within(user[0], testid('chat2-message')).length, 1)
  const kalmex = hud(s, 'msg-kalmex')
  assert.equal(kalmex.length, 1)
  // S28 - CHAT-EXCHANGE-WINDOW: one window: the person's line is its title, Kalmex's words its body (no name dot)
  const [win] = s.ui.root.findAll(n => n.type === 'article' && n.props['data-testid'] === 'chat2-request')
  const titles = within(win, n => n.type === 'h2' && n.props.className === 'k-exchange__q')
  assert.equal(titles.length, 1)
  assert.equal(within(titles[0], n => n.props['data-hud'] === 'msg-user').length, 1)
  assert.equal(within(win, n => n.props['data-hud'] === 'msg-kalmex').length, 1)
  assert.equal(within(kalmex[0], n => n.props['data-hud'] === 'name-dot').length, 0)
  const committed = within(kalmex[0], n => n.props['data-testid'] === 'chat2-answer' && n.props['data-state'] === 'committed')
  assert.equal(committed.length, 1)
  assert.ok(within(kalmex[0], n => n.props['data-hud'] === 'msg-text').length >= 1)
})

test('a chat with saved turns and no request frames can only be read in History', async () => {
  const s = await screen({ harness: true, head: { id: 'c1', can_write: true, message_count: 2 } })
  assert.equal(s.runtime().sendable, 'no')
  assert.equal(byTestId(s.ui, 'chat2-input')[0].props.disabled, true)
  assert.equal(byTestId(s.ui, 'chat2-send')[0].props.disabled, true)
  assert.equal(s.runtime().actions.send('Another request'), false)
  assert.equal(s.posts().length, 0)
})

test('the composer shows keyboard focus on the full chat box', () => {
  const css = screenSource('../chat/chat.css')
  assert.match(css, /\.hud-chat-input:focus-visible[^}]*outline:\s*none/)
  assert.match(css, /\[data-hud="composer"\]:has\(\.hud-chat-input:focus-visible\)\s*\{[^}]*box-shadow:\s*0 0 0 2px/)
  assert.match(screenSource('ChatScreen.jsx'), /className="hud-chat-input k-composer__text"/)
})

test('the chat, its row parts and the chat list use the styles loaded with the kit', () => {
  const src = [screenSource(), screenSource('../chat/ChatsWindow.jsx'), screenSource('../chat/cards/CardParts.jsx')].join('\n')
  const classes = [...src.matchAll(/className="([^"]+)"/g)].flatMap(match => match[1].split(/\s+/))
  assert.deepEqual(classes.filter(c => /^(?:-?[mp][xytrbl]?-\d|gap-\d|grid$|flex$|sticky$|fixed$|top-0$|z-\d|w-full$|h-full$|text-(?:start|end|center)$|overflow-|bg-\[)/.test(c)), [])
})

test('C1: a Send pressed before the chat is ready is held, then goes out exactly once; the words never vanish unsent', async () => {
  const s = await screen({ ready: false })                  // the stream's first frame is not in yet
  const { act } = await import('react-test-renderer')
  const [box] = byTestId(s.ui, 'chat2-input')
  assert.notEqual(box.props.disabled, true, 'the composer takes words while the chat opens')
  await act(async () => box.props.onChange({ target: { value: 'An early question' } }))
  await s.click('chat2-send')
  assert.equal(s.posts().length, 0, 'nothing posted before the chat is ready')
  assert.equal(byTestId(s.ui, 'chat2-input')[0].props.value, 'An early question', 'the words stay in the box while held')
  await s.push([{ type: 'ready', after: 0 }])
  await s.pass(5000)
  assert.equal(s.posts().length, 1, 'the held press goes out once')
  assert.equal(s.posts()[0].body.message, 'An early question')
  assert.equal(byTestId(s.ui, 'chat2-input')[0].props.value, '', 'and leaves the box')
  // the one readiness value: the composer reads only `sendable`, and send refuses only on it
  const src = screenSource('ChatScreen.jsx')
  assert.match(src, /const canSend = sendable !== 'no'/)
  assert.doesNotMatch(src, /rt\.cid && status|!oldChat && !readOnly/, 'no second readiness fact in the composer')
})

test('lows 1: a held Send carries its words and its chat: words changed while it is held, what goes is what was pressed', async () => {
  const s = await screen({ ready: false, harness: true })
  const { act } = await import('react-test-renderer')
  await act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value: 'First words' } }))
  await s.click('chat2-send')
  assert.equal(s.posts().length, 0)
  await act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value: 'Other words' } }))   // changed while held
  await s.push([{ type: 'ready', after: 0 }])
  await s.pass(5000)
  assert.equal(s.posts().length, 1, 'goes out once')
  assert.equal(s.posts()[0].body.message, 'First words', 'what was pressed, not what the box holds now')
  assert.equal(byTestId(s.ui, 'chat2-input')[0].props.value, 'Other words', 'the new words are not lost or sent')
})

test('lows 1: a held Send is dropped when another chat is opened; nothing goes into a chat the words were not typed in', async () => {
  const s = await screen({ ready: false, harness: true })
  const { act } = await import('react-test-renderer')
  const first = s.runtime().cid
  assert.equal(first, 'c1', 'the first chat is open, not ready')
  await act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value: 'Typed in the first chat' } }))
  await s.click('chat2-send')
  assert.equal(s.posts().length, 0, 'held in the first chat')
  await act(async () => { s.runtime().actions.openChat('c2') })                  // another chat is opened while it is held
  await s.push([{ type: 'ready', after: 0 }])
  await s.pass(5000)
  await s.pass(5000)
  assert.equal(s.runtime().cid, 'c2')
  assert.equal(s.runtime().sendable, 'yes', 'the other chat is ready: a press held in the first would have gone out here')
  assert.equal(s.posts().length, 0, 'the held press was pressed in another chat: it does not go out here')
  assert.equal(byTestId(s.ui, 'chat2-input')[0].props.value, 'Typed in the first chat', 'the words stay in the box')
  assert.equal(byTestId(s.ui, 'chat2-send')[0].props['aria-busy'], undefined, 'the hold is gone (Send is not busy)')
})

// New chat, held at the server: the test says when the chat is there (or that it could not be made).
async function between() {
  const made = []
  const s = await screen({ harness: true, onCreate: () => new Promise((done, fail) => made.push({ done, fail })) })
  await s.push([received(1, 'q1', 'an old question'), answer(2, 'q1', 'answer', 'An old answer.'), ev(3, 'request.state', 'q1', { state: 'answered' })])
  const type = value => act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value } }))
  const words = () => byTestId(s.ui, 'chat2-input')[0].props.value
  // `said`: what the press answers its host, once the server has answered
  const press = async () => { const said = {}; await act(async () => { said.end = s.runtime().actions.newChat(); await s.clock.settle() }); return said }
  const settle = async (at, how, value) => { await act(async () => { made[at][how](value) }); await s.push([{ type: 'ready', after: 0 }]); await s.pass(5000) }
  return { s, made, type, words, press, settle }
}

test('New chat: a message sent before the server made the chat goes into the new chat, never into the one that was left', async () => {
  const { s, type, words, press, settle } = await between()
  await type('Unfinished in the old chat')
  assert.equal(byTestId(s.ui, 'chat2-answer').length, 1)
  await press()
  assert.equal(byTestId(s.ui, 'chat2-answer').length, 0, 'the old chat is left at the press, not when the server answers')
  assert.equal(words(), '', 'the box is the new chat\'s')
  await type('First words of the new chat')
  await s.click('chat2-send')
  assert.equal(s.posts().length, 0, 'held: nothing goes into the old chat')
  assert.equal(words(), 'First words of the new chat')
  await settle(0, 'done', { conversation_id: 'c9' })
  assert.deepEqual(s.posts().map(p => [p.path, p.body.message]), [['/brain/v2/chats/c9/requests', 'First words of the new chat']])
  assert.equal(words(), '')
  await act(async () => { s.runtime().actions.openChat('c1') })
  await s.settle()
  assert.equal(words(), 'Unfinished in the old chat', 'the old chat keeps its own unfinished words, and only them')
})

test('New chat: words typed but not sent meanwhile stand in the new chat\'s box', async () => {
  const { s, type, words, press, settle } = await between()
  await press()
  await type('Half a senten')
  await settle(0, 'done', { conversation_id: 'c9' })
  assert.equal(s.runtime().cid, 'c9')
  assert.equal(words(), 'Half a senten')
  assert.equal(s.posts().length, 0)
})

test('New chat that could not be made: the old chat is back, the held message is not sent there and its words stay', async () => {
  const { s, type, words, press, settle } = await between()
  await type('Unfinished in the old chat')
  const pressed = await press()
  await type('For the new chat')
  await s.click('chat2-send')
  await settle(0, 'fail', new Error('no chat'))
  assert.equal(await pressed.end, false, 'the host says that no chat was made')
  assert.equal(s.runtime().cid, 'c1')
  assert.equal(byTestId(s.ui, 'chat2-answer').length, 1)
  assert.equal(s.posts().length, 0, 'nothing goes into a chat it was not written for')
  assert.equal(words(), 'Unfinished in the old chat\nFor the new chat')
})

test('New chat, then another chat opened before it is there: that chat stays open and the held message does not go into it', async () => {
  const { s, type, press, settle } = await between()
  await press()
  await type('For the new chat')
  await s.click('chat2-send')
  await act(async () => { s.runtime().actions.openChat('c2') })
  await settle(0, 'done', { conversation_id: 'c9' })
  assert.equal(s.runtime().cid, 'c2')
  assert.equal(s.posts().length, 0)
})

test('New chat pressed twice while the first is made asks the server once', async () => {
  const { s, made, press, settle } = await between()
  await press()
  await press()
  assert.equal(made.length, 1)
  await settle(0, 'done', { conversation_id: 'c9' })
  assert.equal(s.runtime().cid, 'c9')
})

test('5: a reply with a heading, a list, a table, a code block and a link: kit table and list cards, pre, a; no raw marks', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Show me a report'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
    answer(3, 'q1', 'answer', REPORT), ev(4, 'request.state', 'q1', { state: 'answered' })])
  // S28 - CHAT-EXCHANGE-WINDOW: the kit's table and list, frameless parts of the answer's document
  const cards = (type) => hud(s, `msg-${type}`)
  assert.equal(cards('table').length, 1)
  assert.equal(cards('list').length, 1)
  assert.ok(s.ui.root.findAll(n => n.type === 'pre').length >= 1, 'a code block')
  const links = s.ui.root.findAll(n => n.type === 'a')
  assert.equal(links.length, 1)
  assert.equal(links[0].props.href, 'https://example.org/sales')
  assert.ok(s.ui.root.findAll(n => /^h[1-6]$/.test(n.type)).length >= 1, 'a heading')
  const text = shown(s.ui)
  assert.ok(!text.includes('|') && !text.includes('**') && !text.includes('```'), text)
})

test('D1: a table in a reply always shows what each value is: its column names are kept (never the stacked rows that drop them)', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Show me a report'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
    answer(3, 'q1', 'answer', REPORT), ev(4, 'request.state', 'q1', { state: 'answered' })])
  const [card] = hud(s, 'msg-table')
  const tables = within(card, n => n.props.role === 'table')
  assert.equal(tables.length, 1)
  assert.doesNotMatch(tables[0].props.className, /k-table--stack/, 'the kit\'s stacked rows hide the column names on a phone')
  assert.deepEqual(within(tables[0], n => n.props.role === 'columnheader').map(n => shown({ toJSON: () => n.children })
    .trim()), ['Region', 'Orders'])
  // a wider table on a phone is drawn row by row, each value beside its column's name
  const src = screenSource('../chat/cards/CardParts.jsx')
  assert.match(src, /<KeyValue key=\{k\} label=\{head\[k\] \|\| ''\}>/)
})

test('5: the reply text passes through the kit Markdown and the reply blocks, never as plain words', () => {
  const src = screenSource('rows/KalmexWords.jsx')
  assert.match(src, /<Markdown text=\{block\.text\} of="model" dir=\{dir\} \/>/)
  assert.match(src, /replyBlocks\(text\)/)
})

test('6 and 9: exactly one reply dot per reply; a late answer is drawn once, at the bottom, with its jump line', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Find tenders'), ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: routing() }),
    ev(3, 'ack.committed', 'q1', { text: 'On it, I am looking that up.', reply_to_seq: 1 }),
    ev(4, 'work.created', 'q1', { work_item_id: 'w1', kind: 'long', title: 'Solar tenders', executor: 'worker', budget_usd: 1 }),
    ev(5, 'request.state', 'q1', { state: 'working' }),
    ev(6, 'work.planned', 'q1', { work_item_id: 'w1', steps: [1, 2, 3, 4].map(n => ({ n, title: `Step title ${n}`, state: n === 1 ? 'done' : 'pending' })) }),
    ev(7, 'work.state', 'q1', { work_item_id: 'w1', state: 'running', stopping: false, reason_code: null, spent_usd: 0, budget_usd: 1, executor: 'worker' }),
    ev(8, 'work.step', 'q1', { work_item_id: 'w1', step: { n: 2, title: 'Step title 2', state: 'running' } })])
  const kalmex = hud(s, 'msg-kalmex')
  assert.equal(within(kalmex[0], testid('chat2-ack')).length, 1, 'the ack is Kalmex\'s words')
  const prior = byTestId(s.ui, 'chat2-prior-work')
  assert.equal(prior.length, 1, 'work an earlier version left open: one line')
  assert.equal(prior[0].props['data-hud'], 'status-line')
  await s.push([received(9, 'q2', 'And a quick one', { request_seq: 2 }), ev(10, 'request.outcome', 'q2', { outcome: 'answer', routing: routing() }),
    answer(11, 'q2', 'answer', 'Quick.', { reply_to_seq: 2 }), ev(12, 'request.state', 'q2', { state: 'answered' }),
    answer(13, 'q1', 'result', 'Three tenders.', { written_by: 'work', work_item_id: 'w1', cost_usd: 0.04, cost_basis: 'measured' }),
    ev(14, 'request.state', 'q1', { state: 'done' })])
  assert.equal(s.ui.root.findAll(n => n.props && n.props['data-testid'] === 'chat2-answer' && n.props['data-request-id'] === 'q1').length, 1,
    'drawn once')
  assert.equal(byTestId(s.ui, 'chat2-jump').length, 1)
  for (const row of byTestId(s.ui, 'chat2-request')) {
    assert.ok(within(row, testid('chat2-why')).length <= 1, 'never two dots on one reply')
  }
  assert.equal(byTestId(s.ui, 'chat2-why').length, 2, 'one dot per reply: the quick answer and the late result')
})

test('11: a failed request is one line with Retry; Retry posts one new request of origin retry', async () => {
  const s = await screen()
  await s.push([received(1, 'q0', 'Find the offers'), ev(2, 'request.state', 'q0', { state: 'failed', failure: { plain_key: 'failed' } })])
  assert.equal(s.ui.root.findAll(n => typeof n.type === 'string' && n.props['data-k-part'] === 'failed').length, 0)
  const lines = byTestId(s.ui, 'chat2-failed')
  assert.equal(lines.length, 1)
  assert.equal(within(lines[0], testid('chat2-retry')).length, 1)
  await s.click('chat2-retry')
  if (byTestId(s.ui, 'chat2-retry').length) await s.click('chat2-retry')   // a second fast press: the look holds it
  const retries = s.posts().filter(p => p.body && p.body.origin === 'retry')
  assert.equal(retries.length, 1)
})

// MONEY-GATE-AFTER-LANDING fix round 1, rule 2: every event field that carries an approval (the backend's one list,
// figures.json approvals.events) set to an approval the money format would show below itself; wherever the screen
// shows one, it is rounded up ($0.83), never $0.82. A new place that shows a listed field another way fails here.
const APPROVALS = JSON.parse(readFileSync(new URL('../../../../backend/services/agent/evidence/data/figures.json', import.meta.url),
  'utf8')).approvals.events
const withApproval = (type, data, value) => {
  const out = structuredClone(data)
  for (const path of APPROVALS[type] || []) {
    const keys = path.split('.')
    let node = out
    for (const k of keys.slice(0, -1)) node = (node[k] = node[k] && typeof node[k] === 'object' ? node[k] : {})
    node[keys.at(-1)] = value
  }
  return out
}

test('12d: every approval the chat shows, from every event that carries one, is rounded up and never below', async () => {
  assert.deepEqual(Object.keys(APPROVALS).sort(), ['plan.decided', 'plan.proposed', 'work.created', 'work.state'])
  const steps = [{ n: 1, title: 'Compare' }]
  const sent = [
    ['work.created', { work_item_id: 'w1', kind: 'long', title: 'Market research', executor: 'inline' }],
    ['work.state', { work_item_id: 'w1', state: 'running', stopping: false, reason_code: null, spent_usd: 0.0749,
      executor: 'inline' }],
    ['plan.proposed', { plan_id: 'p1', work_item_id: 'w1', version: 1, state: 'proposed',
      plan: { title: 'Market research', steps } }],
    ['plan.decided', { plan_id: 'p1', work_item_id: 'w1', version: 1, state: 'approved',
      plan: { title: 'Market research', steps } }],
  ]
  const paid = { recorded: true, total_usd: 0.0749, basis: 'measured', open: 0, charges: 1, parts: [{ part: 'work', cost_usd: 0.0749, open: 0 }],
    models: [{ part: 'work', provider: 'anthropic', model: 'claude-sonnet-5-5', cost_usd: 0.0749 }] }
  const s = await screen({ onCharge: () => paid })
  await s.push([received(1, 'q1', 'Research the market'), ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: routing() }),
    ...sent.map(([type, data], i) => ev(3 + i, type, 'q1', withApproval(type, data, 0.823716))),
    answer(20, 'q1', 'result', 'Three suppliers.', { written_by: 'work', work_item_id: 'w1', cost_usd: 0.0749, cost_basis: 'measured' }),
    ev(21, 'request.state', 'q1', { state: 'done' })])
  const text = shown(s.ui)
  assert.match(text, /Approved up to \$0\.83/)
  assert.doesNotMatch(text, /\$0\.82/)
})

const actionWords = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
const sentence = code => actionWords[`chat.actionOutcome.${code}`]

test('saved records show the stored summary, older and unconfirmed receipts keep their outcome', async () => {
  const s = await screen()
  const summary = 'Order 20 sheets of 3 mm aluminium, Monday 28 Dec. You can see it by asking me for your tasks.'
  const record = { kind: 'record', action: 'Create a task', told: { state: 'done', outcome: 'done' } }
  await s.push([received(1, 'q1', 'Add a task'), answer(2, 'q1', 'answer', 'Task request.'),
    ev(3, 'receipt.recorded', 'q1', { ...record, receipt_id: 'r1', summary }),
    ev(4, 'receipt.recorded', 'q1', { ...record, receipt_id: 'r2' }),
    ev(5, 'receipt.recorded', 'q1', { ...record, receipt_id: 'r3', summary: 'Unconfirmed title',
      told: { state: 'done', outcome: 'unknown' } })])
  const cards = byTestId(s.ui, 'chat2-action-outcome')
  for (const [i, text] of [summary, sentence('done'), sentence('unknown')].entries()) {
    assert.ok(within(cards[i], n => n.children.includes(text)).length, text)
  }
  assert.ok(!shown(s.ui).includes('Unconfirmed title'))
})

test('a request shows its recorded action reason and a plain fallback for an unknown reason', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Add an appointment'), answer(2, 'q1', 'answer', 'Calendar request.'),
    ev(3, 'receipt.recorded', 'q1', { receipt_id: 'r1', kind: 'write', action: 'Add an appointment',
      told: { state: 'blocked', outcome: 'failed', reason_code: 'not_connected' } }),
    ev(4, 'receipt.recorded', 'q1', { receipt_id: 'r2', kind: 'write', action: 'Another appointment',
      told: { state: 'blocked', outcome: 'failed', reason_code: 'new_service_reason' } })])
  const words = shown(s.ui)
  assert.ok(words.includes(sentence('not_connected')), words)
  assert.ok(words.includes(sentence('fallback')), words)
  assert.doesNotMatch(words, /not_connected|new_service_reason|chat\.actionOutcome/)
})

for (const due_day of ['2026-12-28', null]) {
  test('a confirmed task retains its buttons when the answer shows the receipt, due ' + due_day, async () => {
    const s = await screen()
    const summary = due_day ? 'Order sheets, Monday 28 Dec.' : 'Order sheets.'
    const told = { state: 'done', outcome: 'done', task_id: 'stored-id', due_day }
    await s.push([received(1, 'q1', 'Add a task'),
      ev(2, 'receipt.recorded', 'q1', { receipt_id: 'r1', kind: 'record', summary, told }),
      answer(3, 'q1', 'result', 'Done: ' + summary)])
    assert.equal(shown(s.ui).split(summary).length, 2)
    assert.equal(s.count('chat2-task-go'), 1)
    assert.equal(s.count('chat2-task-calendar'), due_day ? 1 : 0)
    assert.equal(s.count('chat2-task-day'), due_day ? 0 : 1)
  })
}

test('a failed action and a record with no returned task id cannot offer a calendar write', async () => {
  const s = await screen()
  const record = { kind: 'record', summary: 'Order sheets.' }
  await s.push([received(1, 'q1', 'Add a task'),
    ev(2, 'receipt.recorded', 'q1', { ...record, receipt_id: 'r1', told: { state: 'done', outcome: 'done' } }),
    ev(3, 'receipt.recorded', 'q1', { ...record, receipt_id: 'r2',
      told: { state: 'failed', outcome: 'failed', task_id: 't', due_day: '2026-12-28' } })])
  assert.equal(s.count('chat2-task-go'), 0)
  assert.equal(s.count('chat2-task-calendar'), 0)
})

test('a quick record replaces its checking line and shows the same saved words once', async () => {
  const s = await screen()
  const summary = 'Dana. It is in Customers.'
  await s.push([received(1, 'q1', 'Save Dana'), ev(2, 'ack.committed', 'q1', { text: 'Checking the action.' }),
    ev(3, 'receipt.recorded', 'q1', { receipt_id: 'r1', kind: 'record', summary, told: { state: 'done', outcome: 'done' } }),
    answer(4, 'q1', 'result', 'Done: ' + summary)])
  assert.equal(shown(s.ui).split(summary).length, 2)
  assert.equal(s.count('chat2-ack'), 0)
})

test('a completed handler alone cannot confirm an old outward action', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Send the offer'), answer(2, 'q1', 'answer', 'Your request.'),
    ev(3, 'receipt.recorded', 'q1', { receipt_id: 'r1', kind: 'send', told: { state: 'done' } }),
    ev(4, 'approval.decided', 'q1', { approval_id: 'a1', state: 'done' }),
    ev(5, 'receipt.recorded', 'q1', { receipt_id: 'r2', kind: 'draft', told: { state: 'done', outcome: 'done' } })])
  const receipts = byTestId(s.ui, 'chat2-action-outcome')
  const says = code => n => n.children.includes(sentence(code))
  assert.ok(within(receipts[0], says('unknown')).length)
  assert.ok(within(byTestId(s.ui, 'chat2-approval-outcome')[0], says('unknown')).length)
  assert.ok(within(receipts[1], says('done')).length)
})

test('an approval explains its recorded failure after the decision buttons close', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Add an appointment'), answer(2, 'q1', 'answer', 'Calendar request.'),
    ev(3, 'approval.opened', 'q1', { approval_id: 'a1', title: 'Add an appointment' }),
    ev(4, 'approval.decided', 'q1', { approval_id: 'a1', state: 'failed', action_outcome: 'failed',
      error_code: 'action_not_started' })])
  const words = shown(s.ui)
  assert.ok(words.includes(sentence('action_not_started')), words)
  assert.doesNotMatch(words, /action_not_started|chat\.actionOutcome/)
  assert.equal(byTestId(s.ui, 'chat2-approve').length, 0)
})

test('12: an approval is the gold card; Approve posts the runtime\'s decide route once', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Send it'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
    answer(3, 'q1', 'answer', 'Ready.'), ev(4, 'approval.opened', 'q1', { approval_id: 'a1', title: 'Send the offer' })])
  const card = byTestId(s.ui, 'chat2-approval')
  assert.equal(card.length, 1)
  assert.equal(card[0].props['data-k-part'], 'ask')
  const [win] = s.ui.root.findAll(n => n.type === 'article' && n.props['data-testid'] === 'chat2-request')
  assert.match(win.props.className, /\bk-glass--gold\b/, 'the window is gold while the approval waits')
  await s.click('chat2-approve')
  if (byTestId(s.ui, 'chat2-approve').length) await s.click('chat2-approve')   // a second fast press: the look holds it
  const decides = s.calls.filter(c => /\/brain\/v2\/approvals\/a1\/decide$/.test(c.path))
  assert.equal(decides.length, 1)
  assert.equal(s.calls.filter(c => c.path.includes('/brain/conversation/')).length, 0)
})

test('12b: a plan an earlier version left waiting shows one line and nothing to press, and is never called running', async () => {
  for (const state of ['queued', 'planning', 'running', 'waiting_approval', 'waiting_info', 'paused']) {
    const s = await screen()
    await s.push([received(1, 'q1', 'Research the market'), ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: routing() }),
      ev(3, 'ack.committed', 'q1', { text: 'On it.', reply_to_seq: 1 }),
      ev(4, 'work.created', 'q1', { work_item_id: 'w1', kind: 'long', title: 'Market research', executor: 'inline', budget_usd: null }),
      ev(5, 'request.state', 'q1', { state: 'working' }),
      ev(6, 'plan.proposed', 'q1', { plan_id: 'p1', work_item_id: 'w1', version: 1, state: 'proposed',
        plan: { title: 'Market research', steps: [{ n: 1, title: 'Search' }, { n: 2, title: 'Compare' }], ceiling_usd: 0.823716 },
        cost: { low_usd: 2.5, high_usd: 4 }, spent_before_usd: 0.02, approved_usd: null }),
      ev(7, 'work.state', 'q1', { work_item_id: 'w1', state, stopping: false, reason_code: null, spent_usd: 0, budget_usd: null, executor: 'inline' })])
    assert.equal(byTestId(s.ui, 'chat2-prior-work').length, 1, state)
    assert.match(shown(s.ui), /from an earlier version/)
    assert.doesNotMatch(shown(s.ui), /Working|Planning|Waiting for|\$/, state)
    for (const id of ['chat2-stop', 'chat2-approve', 'chat2-reject']) assert.equal(byTestId(s.ui, id).length, 0, `${state}: ${id}`)
  }
})

test('passing the estimate quietly shows the approved limit and settled work only', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Compare suppliers'), ev(2, 'request.outcome', 'q1', { outcome: 'delegate', routing: routing() }),
    ev(3, 'work.created', 'q1', { work_item_id: 'w1', title: 'Compare' }),
    ev(4, 'plan.decided', 'q1', { plan_id: 'p1', work_item_id: 'w1', version: 1, state: 'approved',
      decision: 'approve', plan: { ceiling_usd: 1.831, likely_usd: 0.24 } }),
    answer(5, 'q1', 'result', 'Three suppliers.', { written_by: 'work', work_item_id: 'w1' }),
    ev(6, 'request.state', 'q1', { state: 'done' })])
  assert.equal(byTestId(s.ui, 'chat2-plan-result').length, 0)
  await s.push([ev(7, 'request.charged', 'q1', { recorded: true, total_usd: 0.43, basis: 'measured', open: 0,
    charges: 2, models: [], parts: [{ part: 'conversation', cost_usd: 0.05, open: 0 }, { part: 'work', cost_usd: 0.38, open: 0 }] })])
  assert.equal(byTestId(s.ui, 'chat2-plan-result').length, 1)
  assert.ok(shown(s.ui).includes('Approved up to $1.84, cost $0.38'), shown(s.ui))
  assert.equal(byTestId(s.ui, 'chat2-plan-card').length, 0)
})

test('23: every control the screen draws posts or changes something; no camera or folder; the model button is the quick select', () => {
  const src = screenSource('ChatScreen.jsx')
  for (const gone of ['chat-camera', 'chat-folder', 'ChatModeButton', 'onCamera', 'onFolder', 'voiceControl']) assert.ok(!src.includes(gone), gone)
  // S10 - MODEL-SELECTOR-M4: the quick select reads only the one view and writes only this chat's pick
  assert.match(src, /<QuickSelect backend=\{backend\} chat=\{rt\.cid\}/)
  const quick = screenSource('QuickSelect.jsx')
  const calls = [...quick.matchAll(/client\.(\w+)\(/g)].map((m) => m[1])
  // S10 - MODEL-SELECTOR-M5: it also closes the mover's notices it shows (closeMoved), never another level's setting
  assert.deepEqual([...new Set(calls)].sort(), ['closeMoved', 'pick', 'unpick', 'view'])
  assert.ok([...quick.matchAll(/client\.pick\('(\w+)'/g)].every((m) => m[1] === 'chat'), 'only this chat changes')
  // back to the model on this computer for jobs: another model kept for all chats goes with it (one choice, owner, 27 Dec)
  assert.deepEqual([...quick.matchAll(/client\.unpick\('(\w+)'/g)].map((m) => m[1]), ['chat', 'person', 'chat'])
})

test('2: static guards: no read of the old switch anywhere in the web app; HudScreen and PhoneChat mount only the one screen', async () => {
  const { readFileSync, readdirSync, statSync, existsSync } = await import('node:fs')
  const { join } = await import('node:path')
  const src = new URL('../../', import.meta.url)
  const walk = (dir) => readdirSync(dir).flatMap(f => {
    const p = join(dir, f)
    return statSync(p).isDirectory() ? walk(p) : [p]
  })
  const hits = walk(src.pathname.replace(/^\/([A-Za-z]:)/, '$1')).filter(f => /\.(jsx?|mjs|json)$/.test(f))
    .filter(f => readFileSync(f, 'utf8').includes(['brain', 'v2'].join('_')))
  assert.deepEqual(hits, [], 'no read of the old switch in frontend/src')
  for (const file of ['../HudScreen.jsx', '../../shell/workspace/PhoneChat.jsx']) {
    const code = readFileSync(new URL(file, import.meta.url), 'utf8')
    assert.doesNotMatch(code, /useChat\b|ChatPanel|ChatColumn/, file)
    assert.match(code, /<ChatScreen /, file)
  }
  assert.ok(!existsSync(new URL('./ChatColumn.jsx', import.meta.url)), 'ChatColumn.jsx does not exist')
})

test('only a confirmed Gmail receipt links to its own mailbox and message', async () => {
  const s = await screen()
  const mail = { mail_result: true, mailbox: 'sales+desk@example.test', gmail_id: 'abc123' }
  const receipt = (n, fields) => ev(n, 'receipt.recorded', 'q1', {
    receipt_id: 'r' + n, kind: 'send', summary: 'Mail result ' + n, told: { ...mail, ...fields },
  })
  await s.push([received(1, 'q1', 'Send the offer'), answer(2, 'q1', 'answer', 'Your request.'),
    receipt(3, { state: 'failed', outcome: 'unknown' }),
    receipt(4, { state: 'failed', outcome: 'failed' }),
    receipt(5, { state: 'done', outcome: 'sent', gmail_id: '../wrong' }),
    receipt(6, { state: 'done', outcome: 'sent' })])
  const links = byTestId(s.ui, 'chat2-gmail')
  assert.equal(links.length, 1)
  assert.equal(links[0].props.href, 'https://mail.google.com/mail/u/?authuser=sales%2Bdesk%40example.test#sent/abc123')
  assert.match(shown(s.ui), /Open in Gmail/)
  assert.match(shown(s.ui), /Mail result 3/)
})

test('a message reads nothing of the chat\'s head; a note of this chat reads it once, however many come meanwhile', async () => {
  let note, about
  const reader = { subscribe(keys, callback, _clear, chat) {
    if (keys.includes('chats.chats')) { note = callback; about = chat }
    return () => {}
  } }
  const s = await screen({ harness: true, reader, head: { id: 'c1', can_write: true, context: {} } })
  assert.equal(about, 'c1', 'a note that names another chat is not for this one')
  const json = s.backend.json
  const reads = []
  s.backend.json = path => {
    if (!path.startsWith('/history/threads/')) return json(path)
    return new Promise(done => reads.push(summary => done({ id: 'c1', can_write: true, context: summary ? { summary } : {} })))
  }
  await act(async () => { assert.ok(s.runtime().actions.send('hello')) })
  const id = s.runtime().latestId
  await s.push([received(1, id, 'hello'), words(id, 0, 'Hello'), ev(2, 'request.outcome', id, { outcome: 'answer', routing: routing() }),
    answer(3, id, 'answer', 'Hello there.'), ev(4, 'request.state', id, { state: 'answered' })])
  assert.equal(reads.length, 0)
  await act(async () => { note() })
  assert.equal(reads.length, 1)
  await act(async () => { note(); note(); note() })
  assert.equal(reads.length, 1, 'one read of an address is out at a time')
  await act(async () => { reads[0]('Earlier words') })
  assert.equal(s.runtime().head.context.summary, 'Earlier words')
  assert.equal(reads.length, 2, 'what came meanwhile is read once more')
  await act(async () => { reads[1]() })
  assert.equal(s.runtime().head.context.summary, undefined)
  assert.equal(reads.length, 2)
})

test('every action sentence follows the current reader including a demotion and a pause by another admin', async () => {
  const { actionOutcome } = await import('./actionOutcome.js')
  const t = (key, options) => actionWords[key] ?? options?.defaultValue
  const records = Object.keys(actionWords).filter(k => /^chat[.]actionOutcome[.][a-z_]+$/.test(k))
  const held = { state: 'blocked', outcome: 'failed' }
  for (const role of ['owner', 'admin', 'member', undefined]) {
    for (const key of records) {
      const reason_code = key.split('.').pop()
      const sentence = actionOutcome(t, { ...held, reason_code }, role)
      const manage = role === 'owner' || role === 'admin'
      if (['paused', 'mode_off', 'switched_off'].includes(reason_code)) {
        assert.match(sentence, manage ? /What Kalmex may do/ : /owner or an admin/)
        assert.doesNotMatch(sentence, /Ask the owner to/)
      } else assert.equal(sentence, actionWords[key + (manage && actionWords[key + '.manage'] ? '.manage' : '')])
    }
  }
})

test('opening another chat waits for its head and can recover without posting', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const s = await screen({ harness: true, globals: { setTimeout, clearTimeout } })
  const read = s.backend.json
  let calls = 0
  s.backend.json = async (path, init) => {
    if (path !== '/history/threads/c2?compact=true') return read(path, init)
    if (++calls <= 2) throw { status: 503 }
    return { id: 'c2', can_write: true }
  }
  await act(async () => { s.runtime().actions.openChat('c2') })
  assert.equal(calls, 1)
  assert.equal(s.runtime().gone, null)
  assert.notEqual(s.runtime().sendable, 'yes')
  await act(async () => { t.mock.timers.tick(1000) })                   // one more try by itself, then the person decides
  await act(async () => { t.mock.timers.tick(3000) })
  assert.equal(calls, 2)
  assert.equal(s.runtime().gone.state, 'failed')
  assert.equal(s.runtime().sendable, 'no')
  await act(async () => { s.runtime().actions.retryOpen() })
  assert.equal(s.runtime().head.id, 'c2')
  assert.equal(s.runtime().gone, null)
  assert.equal(s.posts().length, 0)
})

test('another reader has no approval buttons and a late failed receipt cannot reverse rejection', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Add a task', { author_id: 'someone-else' }),
    ev(2, 'approval.opened', 'q1', { approval_id: 'a1', title: 'Add a task' })])
  for (const control of ['approve', 'reject', 'always-allow']) assert.equal(s.count('chat2-' + control), 0)
  assert.match(shown(s.ui), /Only the person who asked/)
  await s.push([ev(3, 'approval.decided', 'q1', { approval_id: 'a1', state: 'rejected' }),
    ev(4, 'receipt.recorded', 'q1', { receipt_id: 'r1', kind: 'record', allowed_by: { approval_id: 'a1' },
      told: { state: 'failed', outcome: 'failed' } })])
  assert.equal(s.count('chat2-action-outcome'), 0)
  assert.match(shown(s.ui), /action was rejected/)
})

test('a waiting receipt and its uncertain result count once after a later failed card arrives', async () => {
  const s = await screen()
  const receipt = (n, told) => ev(n, 'receipt.recorded', 'q1', {
    receipt_id: 'r' + n, kind: 'send', allowed_by: { approval_id: 'a1' }, told,
  })
  await s.push([received(1, 'q1', 'Send the offer'),
    ev(2, 'approval.opened', 'q1', { approval_id: 'a1', title: 'Send the offer' }),
    receipt(3, { state: 'waiting_approval' }), receipt(4, { state: 'failed', outcome: 'unknown' }),
    ev(5, 'approval.decided', 'q1', { approval_id: 'a1', state: 'failed' })])
  assert.equal(s.count('chat2-action-outcome'), 1)
  assert.equal(byTestId(s.ui, 'chat2-actions')[0].props['data-count'], 1)
  assert.match(shown(s.ui), /not confirmed/i)
})

test('a missing service has one repair button for managers, no duplicate explanation and no dead control', async () => {
  for (const [workspaceRole, ability, label] of [['owner', 'calendar_block', 'Connect Google Calendar'],
    ['admin', 'read_email', 'Connect Gmail'], ['member', 'calendar_read', null], ['owner', 'unknown', null]]) {
    let opened = 0
    const s = await screen({ workspaceRole, onConnections: () => { opened++ } })
    await s.push([received(1, 'q1', 'Check today'), ev(2, 'request.outcome', 'q1', { outcome: 'cannot', routing: routing() }),
      answer(3, 'q1', 'cannot', 'This service needs a connection.', { cannot: {
        reason_code: 'not_connected', status: 'needs_connection', ability_key: ability, way_forward_key: 'ability.way.connect',
      } }), ev(4, 'request.state', 'q1', { state: 'answered' })])
    assert.equal(s.count('chat2-cannot-reason'), 0)
    assert.equal(s.count('chat2-connect'), label ? 1 : 0)
    if (label) {
      assert.ok(shown(s.ui).includes(label))
      await s.click('chat2-connect')
      assert.equal(opened, 1)
    }
  }
})

test('the connections note opens the window once without a service name or a second request', async () => {
  const note = { key: 'chat.action', target: 'connections' }
  const frames = [received(1, 'q1', 'Read my newest mail'),
    answer(2, 'q1', 'answer', 'No mailbox connected.', { notes: [note, note] })]
  let opened = 0
  const onConnections = () => { opened++ }
  const s = await screen({ workspaceRole: 'owner', onConnections })
  await s.push(frames)
  assert.equal(s.count('chat2-connect'), 1)
  assert.match(shown(s.ui), /Connections/)
  await s.click('chat2-connect')
  assert.equal(opened, 1)
  assert.equal(s.posts().length, 0)
  await s.settings('connections')
  const json = s.backend.json
  s.backend.json = async path => path === '/connections' ? { can_change: false } : json(path)
  await s.settings(null)
  assert.equal(s.count('chat2-connect'), 0)
  for (const options of [{ workspaceRole: 'owner' }, { workspaceRole: 'member', onConnections }]) {
    const unavailable = await screen(options)
    await unavailable.push(frames)
    assert.equal(unavailable.count('chat2-connect'), 0)
  }
})

test('actions follow committed evidence in every reply, never the wording', async () => {
  for (const kind of ['answer', 'ask', 'cannot', 'work']) {
    const s = await screen({ workspaceRole: 'owner', onConnections: () => {} })
    const notes = ['read_email', 'send_email', 'calendar_block'].map(ability => ({ key: 'chat.action', target: 'connect', ability }))
    await s.push([received(1, 'q1', 'Check both'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
      answer(3, 'q1', kind === 'work' ? 'answer' : kind, 'Access needed.', { notes, written_by: kind === 'work' ? 'work' : 'conversation' }),
      ev(4, 'request.state', 'q1', { state: 'answered' })])
    assert.equal(s.count('chat2-connect'), 2, kind)
  }
  const s = await screen({ workspaceRole: 'member', onConnections: () => {} })
  await s.push([received(1, 'q1', 'Check'), answer(2, 'q1', 'answer', 'Access needed.', {
    notes: [{ key: 'chat.action', target: 'connect', ability: 'read_email' }] })])
  assert.equal(s.count('chat2-connect'), 0)
  assert.match(shown(s.ui), /owner/)
})

const repairFrames = (...targets) => [
  received(1, 'q1', 'block my calendar'),
  answer(2, 'q1', 'answer', 'Access needed.', { notes: targets.map(target =>
    ({ key: 'chat.action', target, ability: 'calendar_block' })) }),
  ev(3, 'request.state', 'q1', { state: 'answered' }),
]

test('Connections opened separately updates the same exchange without sending until Ask again', async () => {
  const s = await screen({ workspaceRole: 'owner', onConnections() {} })
  let status = 'needs_reconnect'
  const json = s.backend.json
  s.backend.json = path => path === '/connections' ? Promise.resolve({ connections: [
    { provider: 'google', services: ['mail', 'calendar'], status: 'connected', service_states: { calendar: { status } } },
  ] }) : json(path)
  await s.push(repairFrames('connect'))
  assert.equal(s.count('chat2-connect'), 1)
  await s.settings('connections')
  status = 'connected'
  await s.settings(null)
  assert.equal(s.count('chat2-connect'), 0)
  assert.match(shown(s.ui), /Connected/)
  assert.equal(s.posts().length, 0)
  await s.click('chat2-ask-again')
  assert.equal(s.posts().length, 1)
  const { path, body } = s.posts()[0]
  assert.equal(path, '/brain/v2/chats/c1/requests')
  assert.equal(body.message, 'block my calendar')
  await s.push([received(4, body.id, body.message),
    ev(5, 'approval.opened', body.id, { approval_id: 'a1', title: 'Block my calendar' })])
  assert.equal(s.count('chat2-approval'), 1)
  status = 'needs_reconnect'
  await s.settings('connections')
  await s.settings(null)
  assert.equal(s.count('chat2-connect'), 1)
  assert.equal(s.count('chat2-ask-again'), 0)
})

test('chat Connect resends once after the return and replay, unless a newer request exists', async () => {
  const { backToChat } = await import('../../lib/connectFromChat.js')
  for (const newer of [false, true]) {
    const sessionStorage = memoryStorage()
    const options = { workspaceRole: 'owner', onConnections() {}, globals: { sessionStorage } }
    const s = await screen(options)
    await s.push(repairFrames('connect'))
    await s.click('chat2-connect')
    const previous = globalThis.sessionStorage
    globalThis.sessionStorage = sessionStorage
    try {
      assert.equal(backToChat(true), 'c1')
      assert.equal(backToChat(true), null)
    } finally {
      if (previous === undefined) delete globalThis.sessionStorage
      else globalThis.sessionStorage = previous
    }
    const back = await screen({ ...options, ready: false })
    await back.push([{ type: 'ready', after: newer ? 4 : 3 }])
    await back.push(repairFrames('connect').slice(0, 2))
    assert.equal(back.posts().length, 0)
    await back.push(repairFrames('connect').slice(2))
    if (newer) await back.push([received(4, 'q2', 'Something else')])
    assert.deepEqual(back.posts().map(post => post.body.message), newer ? [] : ['block my calendar'])
    await back.push([received(newer ? 5 : 4, 'q3', 'Next')])
    assert.equal(back.posts().length, newer ? 0 : 1)
  }
})

test('budget refresh follows the business cap, ignores stale reads and shares one retry', async () => {
  const browser = browserEnv()
  const s = await screen({ browser, workspaceRole: 'owner', onConnections() {} })
  let resolve
  const old = new Promise(done => { resolve = done })
  const json = s.backend.json
  let usage = old
  s.backend.json = path => path === '/usage' ? usage : json(path)
  await s.push(repairFrames('usage', 'usage'))
  assert.equal(s.count('chat2-ask-again'), 0)
  await s.settings('usage')
  usage = Promise.resolve({ scope: 'business', cap_reached: false })
  await s.settings(null)
  await act(async () => resolve({ scope: 'business', cap_reached: true }))
  assert.match(shown(s.ui), /Budget raised/)
  assert.equal(s.count('chat2-ask-again'), 1)
  await s.click('chat2-ask-again')
  assert.equal(s.posts()[0].body.message, 'block my calendar')
  usage = Promise.resolve({ scope: 'business', cap_reached: true })
  await act(async () => { browser.win.dispatchEvent(new Event('focus')) })
  assert.equal(s.count('chat2-ask-again'), 0)
})

test('members get the owner hint only for all three repairs', async () => {
  const s = await screen({ workspaceRole: 'member', onConnections() {} })
  const json = s.backend.json
  const reads = []
  s.backend.json = path => { reads.push(path); return json(path) }
  await s.push(repairFrames('connect', 'usage', 'models'))
  assert.match(shown(s.ui), /owner/)
  assert.doesNotMatch(shown(s.ui), /Ask again|Add a key|Review monthly budget|Connect Google Calendar/)
  assert.ok(!reads.some(path => path === '/connections' || path === '/usage'))
})

test('AI key repair follows provider changes and window close, ignoring local or rejected keys', async () => {
  const browser = browserEnv()
  const s = await screen({ browser, workspaceRole: 'owner',
    globals: { testWorkspace: { id: 'w1' }, setInterval, clearInterval } })
  const json = s.backend.json
  let provider = { provider: 'fake', state: 'key_rejected' }
  s.backend.json = path => path === '/ai/state' ? Promise.resolve({
    providers: [{ provider: 'local', state: 'works' }, provider], can_add_key: true,
  }) : json(path)
  await s.push(repairFrames('models'))
  await s.settings('models')
  assert.equal(s.count('chat2-add-key'), 1)
  provider = { provider: 'fake', state: 'works' }
  await act(async () => { browser.win.dispatchEvent(new Event('kalmex-ai-changed')) })      // the window says that a key was saved
  await s.settings(null)
  assert.equal(s.count('chat2-add-key'), 0)
  assert.match(shown(s.ui), /Key added/)
  await s.click('chat2-ask-again')
  assert.equal(s.posts()[0].body.message, 'block my calendar')
  provider = { provider: 'fake', state: 'key_rejected' }
  await act(async () => { browser.win.dispatchEvent(new Event('kalmex-ai-changed')) })
  assert.equal(s.count('chat2-ask-again'), 0)
  assert.equal(s.count('chat2-add-key'), 1)
})

test('multiple repairs share one retry and never repeat another author or stale access', async () => {
  const s = await screen({ workspaceRole: 'admin', onConnections() {} })
  const json = s.backend.json
  const accounts = { can_change: true, connections: [{ provider: 'google', status: 'connected', services: ['calendar'] }] }
  s.backend.json = async path => {
    if (path === '/connections') return accounts
    if (path === '/usage') return { scope: 'business', cap_reached: false }
    return json(path)
  }
  await s.push(repairFrames('usage', 'connect'))
  assert.equal(s.count('chat2-ask-again'), 1)
  assert.equal(s.count('chat2-connect'), 0)
  await s.push([received(4, 'q2', 'A newer message')])
  await s.click('chat2-ask-again')
  assert.equal(s.posts()[0].body.message, 'block my calendar')
  await s.push([received(5, 'q3', 'Other author', { author_id: 'p2' }),
    answer(6, 'q3', 'answer', 'Calendar access needed.', {
      notes: [{ key: 'chat.action', ability: 'calendar_block', target: 'connect' }] })])
  assert.equal(s.count('chat2-ask-again'), 1)
  await s.settings('connections')
  s.backend.json = async path => path === '/connections' ? { can_change: false, connections: [] } : json(path)
  await s.settings(null)
  assert.match(shown(s.ui), /owner/)
  assert.equal(s.count('chat2-connect'), 0)
})
