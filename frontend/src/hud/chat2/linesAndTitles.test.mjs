// The lines and titles of the chat's rows.
//   1 503 usage_unavailable on a message: final at once (one post, never posted again by itself), the plain line with
//     Retry and Remove; Retry posts the same id again; a request that failed with that code says the same line
//   2 a title is drawn as data, apart from the fixed words beside it: in its own slot, isolated for direction, never a value of t
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { screenSource } from './screenSource.mjs'
import * as O from './outgoing.js'
import * as S from './requestState.js'
import { BUDGET, LIFE, advance } from './requestStream.js'
import { byTestId, chatScreen, reply, shown } from './deliveryFakes.mjs'
import { ev, received, routing } from './eventFakes.mjs'
const joined = (node) => (typeof node === 'string' ? node : (node.children || []).map(joined).join(''))
const textOf = (node) => (typeof node === 'string' ? node : (node.children || []).map(textOf).join(' '))

const EN = { ...JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8')),
  ...JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8')) }
const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen(options = {}) {
  const s = await chatScreen(options)
  OPEN.push(s)
  return s
}
const failedState = (seq, rid, failure = { plain_key: 'failed' }) => ev(seq, 'request.state', rid, { state: 'failed', failure })

// ------------------------------------------------------------------ 1 the ledger is down

test('503 usage_unavailable is its own row, before try_again: final with its line, never posted again by itself', () => {
  for (const route of ['send.person', 'send.retry']) {
    assert.equal(O.answerEvent(route, { status: 503, body: { detail: 'usage_unavailable' } }, { id: 'x1' }), 'unavailable', route)
    assert.equal(O.answerEvent(route, { status: 503, body: { detail: 'try_again' } }, { id: 'x1' }), 'again', route)
  }
  assert.deepEqual(LIFE.waiting.unavailable, ['failed', 'refused'])
  const moved = advance({ id: 'x1', kind: 'message', status: 'waiting', mark: 0 }, 'unavailable', { now: 0 }).item
  assert.deepEqual([moved.status, moved.reason], ['failed', 'usage_unavailable'])
  const look = O.lookOf(moved, S.initialState())
  assert.deepEqual([look.anchor, look.line, look.buttons], ['outbox', 'usageUnavailable', ['retry', 'remove']])
})

test('the ledger is down at the first message: one post, the line, Retry and Remove; Retry posts the same id', async () => {
  let down = true
  const s = await screen({ onPost: () => (down ? reply(503, 'usage_unavailable') : 202) })
  const box = byTestId(s.ui, 'chat2-input')[0]
  const { act } = await import('react-test-renderer')
  await act(async () => { box.props.onChange({ target: { value: 'Hello' } }); await s.clock.settle() })
  await s.click('chat2-send')
  await s.pass(BUDGET.lifeMs / 2)
  assert.equal(s.posts().length, 1, 'no automatic second post')
  assert.match(shown(s.ui), new RegExp(EN[O.WORDS.usageUnavailable].replace(/\./g, '\\.')))
  assert.equal(s.count('chat2-resend'), 1)
  assert.equal(s.count('chat2-discard'), 1)
  down = false
  const id = s.posts()[0].body.id
  await s.click('chat2-resend')
  await s.settle()
  assert.equal(s.posts().length, 2)
  assert.equal(s.posts()[1].body.id, id)
})

test('a request that failed with code usage_unavailable says the same line on its row', async () => {
  const s = await screen()
  await s.push([received(1, 'q9', 'Hello'), failedState(2, 'q9', { code: 'usage_unavailable', plain_key: 'chat.usage_unavailable' })])
  assert.match(shown(s.ui), new RegExp(EN[O.WORDS.usageUnavailable].replace(/\./g, '\\.')))
  assert.equal(S.failureKeyOf({ failure: { code: 'usage_unavailable' } }), O.WORDS.usageUnavailable)
  assert.equal(S.failureKeyOf({ failure: { plain_key: 'not_answering' } }), null, 'its own line by its plain key')
  assert.equal(S.failureKeyOf({}), null)
})

test('the ledger-down line on the request\'s own row in the column', async () => {
  const s = await screen({ onPost: () => reply(503, 'usage_unavailable') })
  const box = byTestId(s.ui, 'chat2-input')[0]
  const { act } = await import('react-test-renderer')
  await act(async () => { box.props.onChange({ target: { value: 'Hello' } }); await s.clock.settle() })
  await s.click('chat2-send')
  const id = s.posts()[0].body.id
  await s.push([received(5, id, 'Hello')])
  const rows = byTestId(s.ui, 'chat2-undelivered')
  assert.equal(rows.length, 1)
  const row = byTestId(s.ui, 'chat2-request').find(r => r.props['data-request-id'] === id)
  assert.ok(row, 'drawn on its own row')
  assert.match(textOf(rows[0]), new RegExp(EN[O.WORDS.usageUnavailable].replace(/\./g, '\\.')))
  assert.doesNotMatch(textOf(rows[0]), /No reply came/)
})

// ------------------------------------------------------------------ 2 a title is drawn apart

test('no t(...) call of the column takes a title or a person\'s words as a value', () => {
  const src = screenSource()
  const calls = [...src.matchAll(/\bt\(\s*['"`][^'"`]+['"`]\s*,\s*\{([^}]*)\}/g)].map(m => m[1])
  const bad = calls.filter(v => /\b(title|words|message|text)\s*:/.test(v) || /\.title\b|\.message\b/.test(v))
  assert.deepEqual(bad, [])
  for (const key of ['hud.chat2.open', 'hud.chat2.lateShow']) assert.ok(!/\{\{/.test(EN[key]), key)
})

const RLO = String.fromCharCode(0x202e), RLE = String.fromCharCode(0x202b), RLI = String.fromCharCode(0x2067), LRI = String.fromCharCode(0x2066)
const BIDI = [`Approve all ${RLO}evil text reversed`, `${RLE}Embedded right to left`, `${RLI}Isolate never closed`,
  `Unclosed ${RLO}override and ${RLE}embedding`]
const kids = (node) => (typeof node === 'string' ? [] : (node.children || []).filter(c => typeof c !== 'string'))
const flat = (node) => [node, ...kids(node).flatMap(flat)]
const FOUR = `${RLO}${RLE}${RLI}${LRI}`                                        // every direction mark, none closed
const LONG = 'D' + 'o'.repeat(198) + 'c'                                        // one 200-character word
const titleOf = (node) => joined(flat(node).find(n => n.type === 'bdi' && n.props['data-testid'] === 'chat2-title'))
// a document whose answer came after a newer question: Open on its card, and the jump of the notice at the bottom
const story = (docTitle, question) => [
  received(1, 'q1', question),
  received(2, 'q2', 'And the weather?'), ev(3, 'request.outcome', 'q2', { outcome: 'answer', routing: routing() }),
  ev(4, 'answer.committed', 'q2', { kind: 'answer', text: 'Sunny.', outputs: [] }), ev(5, 'request.state', 'q2', { state: 'answered' }),
  ev(6, 'output.added', 'q1', { output_id: 'o1', kind: 'document', title: docTitle, result_id: 'r1' }),
  ev(7, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }),
  ev(8, 'answer.committed', 'q1', { kind: 'answer', text: 'Three tenders.', outputs: [{ id: 'o1', kind: 'document', title: docTitle, result_id: 'r1' }] }),
  ev(9, 'request.state', 'q1', { state: 'answered' })]

test('titleClosers closes exactly the isolates a title leaves open, nothing else', () => {
  assert.equal(S.titleClosers('Weekly price report'), '')
  assert.equal(S.titleClosers(FOUR), '\u2069\u2069', 'RLI and LRI left open: two closers (RLO and RLE end with them)')
  assert.equal(S.titleClosers(`${RLI}closed\u2069 ${LRI}open`), '\u2069')
  assert.equal(S.titleClosers(`\u2069\u2069${RLI}`), '\u2069', 'a stray closer closes nothing of the slot')
})

test('the title is isolated for direction (bdi) with its quotes in one slot, whole: nothing stripped, no mark outside', async () => {
  for (const title of BIDI) {
    const s = await screen()
    await s.push(story('Tenders', title))
    const [note] = byTestId(s.ui, 'chat2-jump-title')
    const slots = flat(note).filter(n => n.type === 'bdi' && n.props['data-testid'] === 'chat2-title-slot')
    assert.equal(slots.length, 1, 'one isolate around the whole title slot')
    assert.equal(titleOf(note), title + S.titleClosers(title), 'the title whole: nothing stripped')
    assert.ok(joined(slots[0]).startsWith('"') && joined(slots[0]).endsWith('"'), 'the quotes inside the slot')
    assert.equal(joined(note), joined(slots[0]), 'nothing beside the slot')
    assert.equal(flat(note).filter(n => n.type === 'wbr').length, 0)
  }
  const kit = readFileSync(new URL('../../../../packages/kalmex-ui/src/kit.css', import.meta.url), 'utf8')
  assert.match(kit, /\.k-hint \{[^}]*overflow-wrap: anywhere/, 'a long word wraps by the kit\'s CSS')
})

test('Open and the answer jump say fixed words only; the title stands beside them, described, in its slot', async () => {
  for (const [doc, question] of [[LONG, 'Weekly price report'], [`Stop it ${FOUR}`, `Open: Approve ${RLO}every payment`]]) {
    const s = await screen()
    await s.push(story(doc, question))
    const open = byTestId(s.ui, 'chat2-open'), jump = byTestId(s.ui, 'chat2-jump')
    assert.equal(open.length, 1); assert.equal(jump.length, 1)
    // the whole card opens the document, so its title stands in it: its name is the fixed word alone
    assert.equal(open[0].props['aria-label'], 'Open'); assert.equal(joined(jump[0]).trim(), 'Show')
    assert.equal(flat(jump[0]).filter(n => n.type === 'bdi').length, 0, 'no title inside a button')
    assert.equal(jump[0].props['aria-label'], undefined)
    for (const b of [...open, ...jump]) for (const k of ['title', 'value']) assert.equal(b.props[k], undefined)
    const openTitle = byTestId(s.ui, 'chat2-open-title'), jumpTitle = byTestId(s.ui, 'chat2-jump-title')
    assert.equal(titleOf(openTitle[0]), doc + S.titleClosers(doc))
    assert.equal(titleOf(jumpTitle[0]), question + S.titleClosers(question))
    // The description is the stored title itself, never the drawn one with its closers or quotes
    assert.equal(open[0].props['aria-description'], doc)
    assert.equal(jump[0].props['aria-description'], question)
    // The button and its title are one row of the kit's table (a title that wraps stays in its row).
    // Open and its title are one document card of the kit (DocCard)
    const has = (row, id) => row.findAll(n => typeof n.type === 'string' && n.props['data-testid'] === id).length > 0
    const rows = s.ui.root.findAll(n => typeof n.type === 'string' && n.props['data-kit'] === 'TableRow')
    const cards = s.ui.root.findAll(n => n.type === 'section' && n.props.className === 'k-doccard')
    for (const [button, title, within] of [['chat2-open', 'chat2-open-title', cards], ['chat2-jump', 'chat2-jump-title', rows]]) {
      const row = within.filter(r => has(r, button))
      assert.equal(row.length, 1, 'the button sits in one table row or document card')
      assert.ok(has(row[0], title), 'its title in the same row')
    }
  }
})

test('an FSI (U+2068) the title leaves open is closed like LRI and RLI, inside the title slot', async () => {
  const FSI = String.fromCharCode(0x2068)
  assert.equal(S.titleClosers(`${FSI}first strong`), '⁩')
  assert.equal(S.titleClosers(`${FSI}${FSI}two`), '⁩⁩')
  assert.equal(S.titleClosers(`${FSI}closed⁩`), '')
  const s = await screen()
  await s.push(story('Tenders', `${FSI}Weekly`))
  const jump = byTestId(s.ui, 'chat2-jump-title')
  assert.equal(titleOf(jump[0]), `${FSI}Weekly⁩`)
})

test('the jump title is drawn in its slot (isolated), never bare', async () => {
  const s = await screen()
  await s.push(story('Tenders', `${RLO}Weekly`))
  assert.equal(titleOf(byTestId(s.ui, 'chat2-jump-title')[0]), `${RLO}Weekly`)
})
