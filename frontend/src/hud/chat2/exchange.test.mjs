// S28 - CHAT-EXCHANGE-WINDOW: one window per exchange; every kind of answer part is drawn inside it.
//
// Fix 2 (check 2, M1 and M2; the orchestrator's design answer): what is drawn is proven on the drawn page, never by
// reading the source. The kinds of answer part come from the data contract (docs/evidence/b5/frames.schema.json, read
// by exchangeCaseFakes.mjs contractKinds): a kind no case carries fails here. Every case is drawn here through the real
// screen (ChatScreen.jsx with its own runtime, react-test-renderer) for its structure (one window per request, the
// question as its title, gold only while a decision waits), and in a real browser by the exchange.browser.*.test.mjs files (exchangeBrowser.mjs), which fail
// on any element inside a window whose computed style draws a box (and open every popover and dialog a case can
// open). The screen's receiver (requestState.js ENUMS) equals the contract's closed lists.
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { byTestId, chatScreen, memoryStorage, type } from './deliveryFakes.mjs'
import { answerAfterDocument, firstLines } from './documents.js'
import { CASES, REPORT_TEXT as REPORT, carried, contractEnums, contractKinds, valuesAt } from './exchangeCaseFakes.mjs'
import { drop, ev } from './eventFakes.mjs'
import { SCHEMA } from './frameContract.mjs'
import { ENUMS } from './requestState.js'

const OPEN = []
afterEach(async () => {
  while (OPEN.length) {
    const s = OPEN.pop()
    try { await s.unmount() } catch { /* gone */ }
  }
})
async function screen(options = {}) {
  const s = await chatScreen(options)
  OPEN.push(s)
  return s
}

const isHost = (n) => typeof n.type === 'string'
const classOf = (n) => String(n.props.className || '')
const exchanges = (s) => s.ui.root.findAll(n => isHost(n) && /\bk-exchange\b/.test(classOf(n)) && n.type === 'article')
const marked = (root, mark) => root.findAll(n => isHost(n) && (mark.testid ? n.props['data-testid'] === mark.testid : n.props['data-hud'] === mark.hud))

/** A case on the screen: its kept outbox, a server that never answers a send, its saved results, what the person does. */
async function drawCase(c) {
  const { outbox, hang, results } = c.setup || {}
  const s = await screen({ ...(outbox ? { storage: memoryStorage(outbox) } : {}), ...(hang ? { onPost: () => 'hang' } : {}) })
  if (results) {
    const json = s.backend.json
    s.backend.json = async (path, init) => {
      const rid = path.match(/^\/history\/results\/([^/?]+)$/)?.[1]
      return rid && results[rid] ? results[rid] : json(path, init)
    }
  }
  if (c.frames.length) await s.push(c.frames)
  if (c.act?.type) await type(s.ui, c.act.type, s.clock)
  await s.pass(5000)
  return s
}

for (const [name, c] of Object.entries(CASES)) {
  test(`${name}: drawn inside its request's one exchange window, the question its title`, async () => {
    const s = await drawCase(c)
    const windows = exchanges(s)
    const requests = byTestId(s.ui, 'chat2-request')
    assert.ok(requests.length >= 1, 'a request is drawn')
    assert.equal(windows.length, requests.length, 'one window per request')
    for (const r of requests) assert.ok(/\bk-exchange\b/.test(classOf(r)) && /\bk-glass\b/.test(classOf(r)), 'the request is the kit exchange, glass')
    for (const w of windows) assert.equal(w.findAll(n => isHost(n) && n !== w && n.props['data-k-exchange'] !== undefined).length, 0, 'no window in a window')
    const marks = marked(s.ui.root, c.mark)
    assert.ok(marks.length >= 1, `${name} is drawn (${c.mark.testid || c.mark.hud})`)
    if (c.between) {
      assert.equal(windows.filter(w => marked(w, c.mark).length).length, 0, `${name} stands between the windows`)
      return
    }
    const at = windows.filter(w => w.props['data-testid'] === c.mark.testid || marked(w, c.mark).length)
    assert.ok(at.length >= 1, `${name} is drawn in a window`)
    for (const w of at) {
      // the question is the window's title: the person's words sit in its header, not in the body
      const title = w.findAll(n => isHost(n) && n.type === 'h2' && /\bk-exchange__q\b/.test(classOf(n)))
      assert.equal(title.length, 1)
      assert.equal(title[0].findAll(n => isHost(n) && n.props['data-testid'] === 'chat2-message').length, 1, 'the question is the title')
    }
    // gold glass only while an approval or a plan waits
    assert.equal(at.some(w => /\bk-glass--gold\b/.test(classOf(w))), !!c.gold, 'gold only while a decision waits')
  })
}

test('the speaker row holds Copy and Share of a plain answer; the PDF and JPG come from Share, no link for an answer', async () => {
  const s = await screen()
  await s.push(CASES.words.frames)
  const heading = s.ui.root.findByProps({ className: 'k-exchange__heading' })
  for (const name of ['copy', 'share']) {
    assert.equal(heading.findAll(n => isHost(n) && n.props['data-testid'] === 'chat2-' + name).length, 1)
  }
  assert.equal(s.count('chat2-copy'), 1)
  assert.equal(s.count('chat2-share'), 1)
  await s.click('chat2-share')
  assert.equal(s.count('chat2-share-pdf'), 1)
  assert.equal(s.count('chat2-share-jpg'), 1)
  assert.equal(s.count('chat2-share-link'), 0, 'a plain answer is no saved document: no link (its chat is private)')
})

const resultRead = (result) => async (path) => (path === '/history/results/r1' ? { id: 'r1', title: 'Bakery waste', answer: REPORT, ...result }
  : path === '/history/resume?compact=true' ? { thread: { id: 'c1' } } : {})

test('a report that is the answer itself is one document card: no words drawn twice, its first lines, Open and Share', async () => {
  const s = await screen()
  s.backend.json = resultRead({ shared: false, can_share: true })
  await s.push(CASES.document.frames)
  await s.pass(100)
  assert.equal(s.count('chat2-document'), 1)
  assert.equal(s.count('chat2-answer-text'), 0, 'the report is not drawn again as words')
  assert.equal(s.count('chat2-open'), 1)
  assert.equal(s.count('chat2-document-share'), 1)
  assert.equal(s.count('chat2-share'), 0, 'one Share per window: the document\'s')
  await s.click('chat2-document-share')
  assert.equal(s.count('chat2-share-link'), 1, 'its author may copy the business-only link')
  assert.equal(s.count('chat2-share-link-note'), 1)
})

// Copy link (check 1, L2): the link opens only a result shared with the business, so the share is made on the server
// before the address reaches the clipboard, and nothing is copied when the server did not share it
async function copyLink(result, share) {
  const did = []
  const clipboard = { writeText: async (text) => { did.push(['copy', text]) } }
  const s = await screen({ globals: { navigator: { onLine: true, clipboard }, location: { origin: 'https://app.example' }, URLSearchParams } })
  const read = resultRead(result)
  s.backend.json = async (path, init) => {
    if (path === '/history/results/r1/share') { did.push(['share', JSON.parse(init.body)]); return share() }
    return read(path)
  }
  await s.push(CASES.document.frames)
  await s.pass(100)
  await s.click('chat2-document-share')
  await s.click('chat2-share-link')
  await s.pass(100)
  return did
}
const LINK = 'https://app.example/history?tab=results&result=r1'

test('Copy link shares the result with the business on the server first, then copies its link', async () => {
  assert.deepEqual(await copyLink({ shared: false, can_share: true }, () => ({ id: 'r1', shared: true })),
    [['share', { shared: true }], ['copy', LINK]])
})

test('Copy link copies nothing when the server did not share the result (refused, or shared: false)', async () => {
  assert.deepEqual(await copyLink({ shared: false, can_share: true }, () => ({ id: 'r1', shared: false })), [['share', { shared: true }]])
  assert.deepEqual(await copyLink({ shared: false, can_share: true }, () => { throw new Error('403') }), [['share', { shared: true }]])
})

test('Copy link of a result already shared copies its link without sharing it again', async () => {
  assert.deepEqual(await copyLink({ shared: true, can_share: false }, () => ({ id: 'r1', shared: true })), [['copy', LINK]])
})

test('a work that made a separate document keeps its words above the card', async () => {
  const s = await screen()
  s.backend.json = resultRead({ shared: true, can_share: false })
  const frames = CASES.document.frames.map(f => (f.type === 'answer.committed' ? { ...f, data: { ...f.data, text: 'I wrote the report.', text_chars: 19 } } : f))
  await s.push(frames)
  await s.pass(100)
  assert.equal(s.count('chat2-document'), 1)
  assert.equal(s.count('chat2-answer-text'), 1)
})

test('a report with a line Kalmex added after it: the card stands for the report, only the added line is drawn', async () => {
  const s = await screen()
  s.backend.json = resultRead({ shared: false, can_share: true })
  const added = REPORT + '\n\nOne source could not be read.'
  const frames = CASES.document.frames.map(f => (f.type === 'answer.committed' ? { ...f, data: { ...f.data, text: added, text_chars: added.length } } : f))
  await s.push(frames)
  await s.pass(100)
  assert.equal(s.count('chat2-document'), 1)
  const words = s.ui.root.findAll(n => typeof n.type === 'string' && n.props['data-testid'] === 'chat2-answer-text')
  assert.equal(words.length, 1)
  const textOf = (n) => (typeof n === 'string' ? n : (n.children || []).map(textOf).join(' '))
  const shown = textOf(words[0])
  assert.match(shown, /One source could not be read/)
  assert.doesNotMatch(shown, /Bake to demand/, 'the report is not drawn again')
})

test('the document rules: only what the answer adds after its saved document is drawn; first lines skip the title', () => {
  assert.equal(answerAfterDocument({ state: 'loading' }, { text: 'x' }), null)
  assert.equal(answerAfterDocument({ state: 'open', value: { answer: ' a\nb ' } }, { text: 'a b' }), '')
  assert.equal(answerAfterDocument({ state: 'open', value: { answer: '# T\n\na b' } }, { text: '# T\n\na  b\n\nAdded.' }), '\n\nAdded.')
  assert.equal(answerAfterDocument({ state: 'open', value: { answer: 'a' } }, { text: 'b' }), 'b')
  assert.equal(answerAfterDocument({ state: 'failed' }, { text: 'b' }), 'b')
  assert.equal(firstLines(REPORT, 'Bakery waste'), 'Bake to demand. Count what is left each day.\nSteps\nCount\nCut\nGive')
})

// ------------------------------------------------------------------ the kinds, from the data contract

test('every kind of answer part the contract names is carried by a case (the kinds come from the contract, not the code)', () => {
  const kinds = contractKinds()
  const got = new Set(Object.values(CASES).flatMap(c => [...carried(c.frames)]))
  const missing = [...kinds.keys()].filter(k => !got.has(k))
  assert.deepEqual(missing, [], 'a kind of answer part with no case: add its case to exchangeCaseFakes.mjs CASES')
  // the contract's own kinds are many and named: events, closed lists and the open parts
  for (const k of ['event answer.committed', 'answer.committed.kind=result', 'open draft', 'open approval_summary', 'plan.proposed.kind=continue']) {
    assert.ok(kinds.has(k), k)
  }
})

test('the screen\'s receiver accepts exactly the contract\'s closed lists (requestState.js ENUMS equals frames.schema.json)', () => {
  assert.deepEqual(Object.fromEntries(Object.entries(ENUMS).map(([k, v]) => [k, [...v].sort()]).sort()),
    Object.fromEntries(Object.entries(contractEnums()).map(([k, v]) => [k, [...v].sort()]).sort()))
})

test('every open part of the contract names an event of the contract and a path a case fills', () => {
  for (const [name, part] of Object.entries(SCHEMA.answer_parts.open)) {
    assert.ok(Object.hasOwn(SCHEMA.durable_events, part.event), `${name}: ${part.event}`)
    assert.ok(typeof part.what === 'string' && part.what, name)
    const filled = Object.values(CASES).some(c => c.frames.some(f => f.type === part.event && valuesAt(f.data, part.path).length))
    assert.ok(filled, `${name}: no case fills ${part.event} ${part.path}`)
  }
})

test('a kind is found in the frames that carry it, and only there (the reader of the kinds)', () => {
  assert.ok(carried(CASES.continue.frames).has('plan.proposed.kind=continue'))
  assert.ok(!carried(CASES.plan.frames).has('plan.proposed.kind=continue'))
  assert.ok(carried(CASES.question.frames).has('answer.committed.form.fields[].kind=amount'))
  assert.ok(carried(CASES.reconnect.frames).has('open connection_notice'))
  assert.ok(!carried(CASES.words.frames).has('open connection_notice'))
  assert.deepEqual(valuesAt({ a: [{ b: 1 }, { b: 2 }, {}] }, 'a[].b'), [1, 2])
})

test('every case draws its mark, says what it is, and its frames are the contract\'s (eventFakes refuses others)', () => {
  for (const [name, c] of Object.entries(CASES)) {
    assert.ok(typeof c.what === 'string' && c.what && (c.mark.testid || c.mark.hud), name)
    assert.ok(Array.isArray(c.frames), name)
  }
})

test('exchange browser tests take computed styles through the settled reader', () => {
  const directory = new URL('./', import.meta.url)
  const directStyleRead = /\b(?:getComputedStyle|computedStyleMap|pageCheck|sizeCheck|containersNow)\b/
  for (const file of readdirSync(directory).filter(name => /^exchange\.browser\..*\.test\.mjs$/.test(name))) {
    const source = readFileSync(new URL(file, directory), 'utf8')
    assert.equal(source.match(directStyleRead)?.[0], undefined, `${file}: use the settled style reader in exchangeBrowser.mjs`)
  }
  const helper = readFileSync(new URL('exchangeBrowser.mjs', directory), 'utf8')
  const directEvaluation = /\.evaluate(?:Handle)?\(\s*(?:pageCheck|sizeCheck|containersNow)\b/
  assert.equal(helper.match(directEvaluation)?.[0], undefined, 'use the settled style reader in the browser helper')
})

test('work being set up: one line at a time; the stored line takes its place, a dropped one leaves nothing', async () => {
  const s = await drawCase(CASES.starting)
  assert.equal(byTestId(s.ui, 'chat2-starting').length, 1)
  assert.equal(byTestId(s.ui, 'chat2-answer').length, 0, 'it is a state, not an answer')
  await s.push([drop('q1', { part: 'ack' })])
  assert.equal(byTestId(s.ui, 'chat2-starting').length, 0)
  const again = await drawCase(CASES.starting)
  await again.push([ev(2, 'ack.committed', 'q1', { text: 'Working on this in the background: Wedding cake prices. The result will appear here.', reply_to_seq: 1 })])
  assert.equal(byTestId(again.ui, 'chat2-starting').length, 0)
  assert.equal(byTestId(again.ui, 'chat2-ack').length, 1)
})
