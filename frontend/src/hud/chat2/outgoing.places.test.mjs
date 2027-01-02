// The places that post: a control that posts is drawn only from the look
// of its place (`failedRowLook`, `answerStopLook` in outgoing.js), and the column keeps no record
// of what was sent. It covers the places that could decide a fact outside `lookOf`
// (a Stop answered 409 not_now coming back as a button that posts nothing), a second owner in the column, Remove of a
// message in flight, and a static guard on the column's own state.
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import * as O from './outgoing.js'
import { EVENTS, LIFE, advance, endOf } from './requestStream.js'
import { initialState, reduce } from './requestState.js'
import { answerFor, byTestId, chatScreen, reply, routeAnswer, shown } from './deliveryFakes.mjs'
import { screenSource } from './screenSource.mjs'
import { ev, received, words } from './eventFakes.mjs'

const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen(options = {}) {
  const s = await chatScreen(options)
  OPEN.push(s)
  return s
}

// ------------------------------------------------------------------ the stream's events

const WRITING = [received(1, 'q1', 'Write me a story'), words('q1', 0, 'The baker opened before dawn. ')]       // an answer being written: it has the Stop
const FAILED = [received(1, 'q0', 'Find the offers'), ev(2, 'request.state', 'q0', { state: 'failed', failure: { plain_key: 'failed' } })]
const fold = (frames, s = initialState()) => frames.reduce((x, f) => reduce(x, f).state, s)

// what posts: every control of the column that sends something when pressed
const POSTING = ['chat2-resend', 'chat2-retry', 'chat2-answer-with', 'chat2-stop']
const enabled = (s, id) => byTestId(s.ui, id).filter(n => !n.props.disabled)

// ------------------------------------------------------------------ generated: every answer leaves a line or a control

const ROUTE_KINDS = { 'send.person': ['message'], 'send.retry': ['retry'], stop: ['stop'] }
const ITEM = {
  message: { id: 'x1', kind: 'message', target: null, message: 'Hi' },
  retry: { id: 'x1', kind: 'retry', target: 'q0', message: 'Hi', origin: 'retry', originRef: 'q0' },
  stop: { id: `stop:${O.ANSWER_STOP}q1`, kind: 'stop', target: `${O.ANSWER_STOP}q1`, message: '' },
}
// the stream as it stands when the answer comes: the target still open, the item shown or not
function streamOf(kind, shownYet) {
  if (kind === 'stop') return fold(WRITING)
  return fold([...(kind === 'retry' ? FAILED : []), ...(shownYet ? [received(10, 'x1', 'Hi', kind === 'retry' ? { origin: 'retry', origin_ref: 'q0' } : {})] : [])])
}
/** The look of the item's place with the target open (the stream has not caught up), as the column asks for it. */
function placeOf(kind, item, state) {
  const out = item.status === 'removed' ? { live: [], ended: [item] } : { live: [item], ended: [] }
  if (kind === 'stop') return O.answerStopLook('q1', state, out, true)
  return O.rowLook('x1', state, out) || O.outboxLooks(state, out).find(l => l.of.id === 'x1') || null
}
// the route says the answer ended first (409 not_now): until the stream shows that end the Stop is back, and a press of it
// posts (the column test below presses it)
const stopIsBack = (kind, end) => kind === 'stop' && end === 'already'
const IDLE_ENDS = ['person', 'settled', 'stranger']
const drawsSomething = (l) => !!l && (!!l.line || l.buttons.length > 0)

test('every answer of every route, for every kind, start and receipt, leaves a line or a control at its place; no place falls back to its idle controls after an answer', () => {
  let rows = 0
  let cases = 0
  const problems = []
  for (const [route, kinds] of Object.entries(ROUTE_KINDS)) {
    for (const kind of kinds) {
      for (const row of O.rowsOf(route)) {
        rows += 1
        for (const status of ['waiting', 'sent']) {
          for (const shownYet of kind === 'stop' ? [false] : [false, true]) {
            for (const adopted of row.adopted ? [false, true] : [false]) {
              if (adopted && !shownYet) continue          // a request this screen only watched is one the stream shows
              const state = streamOf(kind, shownYet)
              const event = O.answerEvent(route, answerFor(route, row, 'x1'), { id: ITEM[kind].id, adopted })
              const moved = advance({ ...ITEM[kind], status, confirmed: status === 'sent', witnessed: shownYet, adopted, mark: 0 }, event, { now: 0 }).item
              if (moved.status === 'removed') moved.end = endOf(event)
              const look = placeOf(kind, moved, state)
              const at = `${route} ${row.status} ${row.reason} (${event}) ${kind} ${status} shown=${shownYet} adopted=${adopted}`
              cases += 1
              // a message or a retry has no control to fall back to: its row is the stream's once shown, and a 2xx
              // writer null (the request ended) leaves it to the stream, or gone when older than the replay
              const streamDraws = ['message', 'retry'].includes(kind) && (shownYet || event === 'ended')
              if (!drawsSomething(look) && !streamDraws) problems.push(`${at}: the place draws nothing`)
              if (look?.idle && !stopIsBack(kind, moved.end)) problems.push(`${at}: the place fell back to its idle controls`)
            }
          }
        }
      }
    }
  }
  assert.deepEqual(problems, [])
  assert.equal(rows, 82, 'every row of the HTTP answers table, send.retry walked as its own kind')
  assert.ok(cases > 200)
})

test('every end of every kind with its target open draws a line or a control; only the person\'s and the stream\'s ends give the place back', () => {
  const ends = [...new Set(EVENTS.filter(e => Object.values(LIFE).some(row => row[e]?.[0] === 'removed')).map(endOf))]
  assert.deepEqual([...ends].sort(), ['already', 'ended', 'person', 'settled', 'stranger'])
  const problems = []
  for (const kind of Object.keys(O.KINDS)) {
    for (const end of ends) {
      for (const shownYet of [false, true]) {
        const item = { ...ITEM[kind], status: 'removed', end, witnessed: shownYet }
        const look = placeOf(kind, item, streamOf(kind, shownYet))
        const at = `${kind} ended ${end} shown=${shownYet}`
        if (IDLE_ENDS.includes(end)) continue
        // a message or a retry: drawn by the stream once shown; `ended` is a row older than the replay; `already` no
        // answer of its route gives
        const streamDraws = ['message', 'retry'].includes(kind) && (shownYet || ['ended', 'already'].includes(end))
        if (!drawsSomething(look) && !streamDraws) problems.push(`${at}: the place draws nothing`)
        if (look?.idle && !stopIsBack(kind, end)) problems.push(`${at}: idle controls after an end that is not the person's or the stream's`)
      }
    }
  }
  assert.deepEqual(problems, [])
})

// the same in the real column: press, the route answers with the row, then every drawn posting control posts
test('a Stop answered with every row of its route draws a line or a control from its look, and every control drawn posts', async () => {
  const problems = []
  for (const row of O.rowsOf('stop')) {
    let n = 0
    const first = (id) => {
      n += 1
      if (n > 1) return 'hang'
      const a = answerFor('stop', row, id)
      return a.status === null ? 'drop' : a
    }
    const s = await screen({ onPost: (b) => first(b.id), onStop: () => first(null) })
    await s.push(WRITING)
    await s.click('chat2-stop')
    const at = `stop ${row.status} ${row.reason}`
    const controls = POSTING.filter(id => enabled(s, id).length)
    const disabled = POSTING.filter(id => byTestId(s.ui, id).some(b => b.props.disabled))
    if (!s.count('chat2-stop-failed') && !controls.length && !disabled.length) problems.push(`${at}: nothing drawn`)
    for (const id of controls) {
      const before = s.calls.length
      const [button] = enabled(s, id)
      await s.click(id, byTestId(s.ui, id).indexOf(button))
      if (s.calls.length === before) problems.push(`${at}: ${id} drawn and pressed, nothing posted`)
      break
    }
    await s.unmount()
    OPEN.pop()
  }
  assert.deepEqual(problems, [])
})

// ------------------------------------------------------------------ Remove of a message whose post is in flight

test('Remove of a message whose post is in flight: the late answer is not applied; the stream shows what the server did', async () => {
  let release = null
  const s = await screen({ onPost: (b, n) => (n === 1 ? reply(422, 'invalid') : new Promise(r => { release = r })) })
  const { act } = await import('react-test-renderer')
  await act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value: 'Hello' } }))
  await s.click('chat2-send')
  const { id } = s.posts()[0].body
  await s.click('chat2-resend')
  assert.equal(s.posts().length, 2, 'the same message again, on its way')
  await s.click('chat2-discard')
  assert.equal(s.count('chat2-request'), 0)
  release({ status: 202, body: routeAnswer(id, 'started') })
  await s.settle()
  assert.equal(s.count('chat2-request'), 0, 'the late 2xx is not applied')
  await s.push([received(10, id, 'Hello')])
  assert.ok(byTestId(s.ui, 'chat2-request').some(r => r.props['data-request-id'] === id), 'its own row shows what was sent')
  await s.pass(60000)
  assert.equal(s.posts().length, 2, 'the removed id is never posted again')
})

// ------------------------------------------------------------------ three cases no test caught before

test('the stream\'s Retry comes back once its retry item ends (Remove, or its request moves on), and pressing it posts', async () => {
  const s = await screen({ onPost: () => reply(409, 'request_conflict') })
  await s.push(FAILED)
  await s.click('chat2-retry')
  assert.equal(s.posts('retry').length, 1)
  assert.equal(s.count('chat2-retry'), 0, 'one press, one retry: no second Retry while it lives')
  await s.click('chat2-discard')
  assert.equal(s.count('chat2-retry'), 1, 'its retry item removed: the Retry is back')
  await s.click('chat2-retry')
  assert.equal(s.posts('retry').length, 2, 'and it posts')
  const second = s.posts('retry')[1].body.id
  const t = await screen({ onPost: () => 202 })
  await t.push(FAILED)
  await t.click('chat2-retry')
  const rid = t.posts('retry')[0].body.id
  assert.notEqual(rid, second)
  await t.push([received(5, rid, 'Find the offers', { origin: 'retry', origin_ref: 'q0' }), ev(6, 'request.state', rid, { state: 'failed', failure: { plain_key: 'failed' } })])
  assert.equal(byTestId(t.ui, 'chat2-retry').length, 2, 'the retry request failed too: each failed row has its Retry')
  await t.click('chat2-retry', 0)
  assert.equal(t.posts('retry').length, 2)
})

test('a message that fails again after every Retry draws Retry and Remove once after every failure', async () => {
  const s = await screen({ onPost: () => reply(422, 'invalid') })
  const { act } = await import('react-test-renderer')
  await act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value: 'Hello' } }))
  await s.click('chat2-send')
  for (let round = 0; round < 5; round += 1) {
    assert.deepEqual([s.count('chat2-resend'), s.count('chat2-discard')], [1, 1], `failure ${round + 1}`)
    assert.match(shown(s.ui), /Not sent/)
    await s.click('chat2-resend')
  }
  assert.equal(s.posts().length, 6)
})

// ------------------------------------------------------------------ the column keeps no record of what was sent

// The one chat screen (ChatScreen.jsx, its runtime hook useChatRuntime.js and its rows) holds the
// rule the scaffold column held: no record of what was sent
const COLUMN = screenSource()
// the screen's own state: UI-only names, each with its reason; anything else is a second owner of a fact
const COLUMN_STATE = Object.freeze({
  'RequestProvider.view': 'which rows to light and which reader or sheet to open',
  'Sheet.ref': 'the sheet whose focus returns to the opener',
  'useRecent.previous': 'the preceding visible ids, for deciding which cards leave with a short delay',
  'useRecent.recent': 'the ids to leave visible during that delay',
  'Request.open': 'the row whose details are visible',
  'Request.kept': 'whether Always was kept, as the server answered',
  'useCardFocus.focused': 'the control to replace when a card leaves',
  'RequestPanel.editId': 'the card with an unfinished field',
  'RequestProvider.away': 'the draft cards put away with Not now on this screen (the draft and its link under the answer stay)',
  'Reader.ref': 'the mail reader to focus on open',
  'Reader.lacksBox': 'whether the server said no Gmail is connected: it draws Connect Gmail in place of Send, nothing about a sent mail',
  'Reader.own': 'the unsaved words in the mail editor',
  'Reader.opened': 'the written mail as the server held it when its window was opened',
  'Reader.settled': 'whether this window was given on or decided, so that it keeps nothing behind it',
  'Reader.kept': 'the last words this window gave to the draft, so the same are not sent twice',
  'Reader.leaving': 'what to do when the window is left, as of the last drawing',
  'useStored.now': 'the written mail as the server holds it, for its card and its window',
  'Reader.busy': 'a press to ask for a new draft card is in flight',
  'Reader.problem': 'the last refusal to prepare or copy a draft',
  'RunningProvider.records': 'the steps read from the job flow endpoint when no live steps have arrived',
  'RunningLine.opened': 'the running item whose steps are open',
  'RunningLine.focused': 'the control of the line the keyboard was on, to go on from its exchange when the work ends',
  'Card.open': 'an ended action opened by a press',
  'Detail.open': 'the folded text of a card opened by a press',
  'Destination.expanded': 'whether the person expanded the full link address on this screen',
  'Card.steps': 'the window with the steps of a job, opened by a press',
  'FromNowOn.saved': 'the model that answers was just saved as the choice, for the line that says so (the setting itself is the server\'s)',
  'FromNowOn.busy': 'that press is on its way',
  'FromNowOn.problem': 'why that press was refused',
  'ReplyDot.dot': 'the dot element, the anchor of its popover',
  'ReplyDot.open': 'the reply dot\'s popover is open (a toggle of this screen)',
  'ReplyDot.steps': 'how this answer was made is open in its window (a toggle of this screen)',
  'ResultView.result': 'the saved result the Open dialog read (a GET; nothing sent)',
  'ResultView.failed': 'that read failed',
  'ResultView.gone': 'the one outcome of a Result that cannot be given (lib/chatOutcome.js), drawn by ChatOutcome',
  'SavedFacts.busy': 'the Undo button of a saved line while its press is answered; the fact itself is the store\'s',
  'SavedFacts.failed': 'the line saying an Undo was refused',
  'SavedFacts.states': 'the fact store\'s own word on each saved fact (saved, undone, changed), read from the server and never kept as a record of what was sent',
  'ShareButton.anchor': 'the Share button, the anchor of its menu',
  'ShareButton.open': 'the Share menu is open (a toggle of this screen)',
  'ShareButton.busy': 'a PDF, a JPG or the link is being made (one press at a time; nothing recorded)',
  'useResult.got': 'the saved result a document card read (a GET, the same read as Open; nothing sent)',
  'useChatRuntime.cid': 'which chat is open',
  'useChatRuntime.head': 'the open chat\'s head from History (whose it is, whether it can be written, its saved count)',
  'useChatRuntime.gone': 'why the open chat\'s head cannot be read: in my trash, or no longer available (a server read)',
  'useChatRuntime.opening': 'a counter that looks for the chat to open first once more, after that read failed (nothing sent)',
  'useChatRuntime.headOf': 'the head the server\'s own answer brought with a chat, and the one read of the open chat\'s head',
  'useChatRuntime.plain': 'the ids of messages this window sent without a picture: their arrival reads no pictures (no record of how they went)',
  'useChatRuntime.state': 'the stream\'s reducer state (the stream owns it; nothing this screen sent)',
  'useChatRuntime.stateRef': 'the same state, for followChat\'s getState and the press handlers',
  'useChatRuntime.target': 'the message a link opened the chat at (nothing sent)',
  'useChatRuntime.status': 'the stream\'s connection: loading, live, reconnecting, closed',
  'useChatRuntime.newest': 'the newest event the stream\'s first frame named (0: the runtime holds nothing of this chat)',
  'useChatRuntime.outbox': 'the outbox object itself, the one owner of every sent thing (not a copy of its facts)',
  'useChatRuntime.replaying': 'true while the chat is read again from zero after a forget: a flag of the screen, no fact of a request',
  'useChatRuntime.charges': 'the requests whose ledger total this open chat already read (GET, nothing sent)',
  'ChatScreen.modelReads': 'a counter that reads the model setting again when its menu opens (a GET; nothing sent)',
  'ChatScreen.draft': 'the composer text before Send',
  'ChatScreen.pics': 'the pictures of the composer before Send (id, name, state of the upload): a draft like the text, never a sent fact',
  'ChatScreen.uploads': 'the uploads in flight of those pictures (an abort handle each)',
  'LateNotice.seen': 'the late answer was seen in the readable area: a read mark of this screen (kept in browser storage under the answer\'s receipt, so another tab can dismiss the same notice); it says nothing about what was sent',
  'useChatRuntime.leaving': 'New chat was pressed and its chat is not there yet: no chat is open (nothing sent)',
  'useChatRuntime.made': 'the chat the last New chat press made (a Send pressed meanwhile goes there and nowhere else)',
  'useChatRuntime.starting': 'which New chat press is the newest one (a ref; an older one that ends later opens nothing)',
  'useChatRuntime.finding': 'the look for the chat to open first, given up when a new chat is asked for',
  'useChatRuntime.focusChat': 'the chat New chat just made, whose composer takes the focus once (a ref; nothing sent)',
  'QuestionFields.sent': 'Send answers or Use your defaults was pressed and the outbox took the message: the controls go at once (one press, one message)',
  'QuestionFields.given': 'the answers typed or tapped into the fields of a question before Send answers (like the composer draft; nothing sent)',
  'ChatScreen.held': 'a Send pressed while the chat was not ready yet: one press (its words and its chat), held until it can go',
  'ChatScreen.fadeEnd': 'the transcript is read above its end: its bottom edge fades (a look of the scroll position)',
  'ChatScreen.fadeNow': 'the bottom fade as last written on the element, so it is written only when it changes',
  'ChatScreen.problem': 'the composer\'s own line (a picture not read yet, a message too long)',
  'ChatScreen.dragging': 'a file is dragged over the page (the drop overlay)',
  'ChatScreen.opened': 'which saved result is open',
  'ChatScreen.dragDepth': 'how deep the drag is in the page (enter and leave counts)',
  'ChatScreen.inputRef': 'the composer element (focus, height)',
  'ChatScreen.filesRef': 'the hidden file input of Attach',
  'ChatScreen.logRef': 'the transcript element (scroll, selection)',
  'ChatScreen.pressed': 'a press on the transcript or its scrollbar is held: its scrolls are the person\'s (nothing sent)',
  'ChatScreen.place': 'the place read in the transcript (the request at its top edge, or the newest line), kept in chatKeep.js',
  'ChatScreen.restoring': 'the kept place this screen goes back to once its request is drawn (a layout switch keeps the place)',
  'ChatScreen.jumped': 'the link to one message already followed, so the chat scrolls to it once',
  'ChatScreen.kept': 'the kept place as last written, read when the transcript changes size (its lines wrap anew)',
  'ActionCards.open': 'the request history expanded by the reader',
  'Part.own': 'the words typed into one field of a card, until they are kept or dropped (UI only; the card itself comes from the record)',
  'ActionsShown.lines': 'the actions under an answer as the action record gives them now (read again on every draw, nothing sent)',
  'ActionsShown.problem': 'why that read failed (UI only)',
  'ChatScreen.personAt': 'when the person last moved the transcript (UI only): only their scroll moves the place read',
})
const MODULE_NAMES = Object.freeze({
  closingOf: 'the window an answer closes, read from its note (a pure function; no record)',
  CLOSE: 'the address an answer gives a window it closes (rows/OpenThis.jsx)',
  GMAIL: 'the one site a row of mails may lead to (rows/MailList.jsx)',
  GROUPS: 'the order of the groups in the list of pages (rows/PlaceList.jsx)',
  Running: 'the context for the line of running work in its exchange',
  openItemHref: 'the link to an open item\'s chat and request (a pure function of the item; no record)',
  kind: 'the words of an open item\'s kind (a pure function of the item; no record)',
  status: 'the words of an open item\'s status (a pure function of the item; no record)',
  NO_OPTIONS: 'the empty delivery options (tests pass their own)',
  AI_FAILS: 'the failure reasons that say the AI cannot answer for this business: each ends in Add a key (a constant list of words keys of reasons, no record)',
  PLACE: 'which places of Kalmex an answer may open (OpenThis.jsx, a constant pattern; no record)',
  WEB: 'what a web address starts with (a constant pattern; no record)',
  WHAT: 'the kinds of things an answer may open that have a button word of their own (a constant list; no record)',
  labelOf: 'the words of such a button (a pure function of the note; no record)',
  aboutOf: 'what a card is about, for its line (a pure function of the action; no record)',
  BETWEEN: 'the frozen empty view while New chat waits for its chat: no chat is open, nothing can be sent',
  NO_ITEMS: 'the frozen empty outbox view while no chat is open',
  NO_SUBSCRIBE: 'the no-op subscription while no chat is open',
  CHARGE_READS: 'how many times the charge of a request is read while it is open (a read, nothing sent)',
  CHARGE_AGAIN_MS: 'the wait between two reads of an open charge',
  pause: 'a wait of the runtime (the clock of the outbox in tests)',
  age: 'the format of how long an item waits (a constant)',
  dollars: 'the money format',
  jobEndedOf: 'the end of a background job an answer tells (a pure function of the answer; no record)',
  standing: 'how an action stands, in one word of its own card (a pure function of the action; no record)',
  ACCENT: 'the approved accent colour name (a kit setting)',
  FADE_TOP: 'the transcript top edge fade (a look)',
  FADE_BOTH: 'the transcript top and bottom edge fade (a look)',
  MAX_MESSAGE: 'the runtime\'s cap of one message',
  TEXT_EXTENSIONS: 'the file endings read as text',
  TEXT_STYLE: 'the approved reply type (exported: the Checking slot measures one line of it)',
  COLUMN: 'the column layout of a request',
  USER_LINE: 'the approved look of the person\'s line',
  part: 'one line of a mail beside its text: an address, or what to look at before sending (a function, no state)',
  questionTitle: 'the title a shared answer\'s PDF and JPG carry: the question\'s first line (a function, no state)',
  hasDropped: 'whether a request has lines of a model that did not answer (a function of the request, no state)',
  actionsShownOf: 'which actions an answer looked at, from its note (a function of the answer, no state)',
  hasDot: 'whether a request has a reply dot: a reason or a cost (a function of the request, no state)',
})
const IMPORTS = Object.freeze({
  // The answer's Stop look and the Stop target's prefix (a constant)
  './outgoing.js': ['ANSWER_STOP', 'answerStopLook', 'failedRowLook', 'outboxLooks', 'pressOf', 'rowLook'],
  './requestStream.js': ['createOutbox', 'createWarm', 'followChat', 'newRequestId'],
})

function componentAt(index) {
  const before = COLUMN.slice(0, index)
  const all = [...before.matchAll(/^(?:export (?:default )?)?function (\w+)/gm)]
  return all.length ? all.at(-1)[1] : '(module)'
}

test('the column keeps no record of what was sent: its state is an allowlist of UI-only names; its looks come only from outgoing.js', () => {
  // its imports: the looks only from outgoing.js; from the stream module only what creates and feeds the outbox
  for (const [from, names] of Object.entries(IMPORTS)) {
    const found = [...COLUMN.matchAll(new RegExp(`import \\{([^}]+)\\} from '${from.replace(/\./g, '\\.')}'`, 'g'))]
    assert.equal(found.length, 1, `one import from ${from}`)
    assert.deepEqual(found[0][1].split(',').map(n => n.trim()).filter(Boolean).sort(), [...names].sort(), `the names imported from ${from}`)
  }
  assert.doesNotMatch(COLUMN, /\blookOf\b|\bpressedForms\b|\bliveRetryOf\b|\badvance\b|\bLIFE\b/,
    'the column reads looks through the places only')
  // useState, useRef and useKept (the chat's one store of what the person is doing, chatKeep.js: UI state that outlives
  // a layout switch): exactly the allowlist, each declared once by name
  const hooks = [...COLUMN.matchAll(/\b(useState|useRef|useKept)\(/g)]
  const declared = []
  // a state read only through its setter (`const [, redraw]`) is named by the setter
  for (const m of COLUMN.matchAll(/const \[(\w*), (\w+)\] = use(?:State|Kept)\(|const (\w+) = useRef\(/g)) declared.push(`${componentAt(m.index)}.${m[1] || m[2] || m[3]}`)
  assert.equal(declared.length, hooks.length, 'every useState / useRef / useKept is a named declaration')
  assert.deepEqual(declared.sort(), Object.keys(COLUMN_STATE).sort())
  for (const reason of Object.values(COLUMN_STATE)) assert.ok(reason.length > 10)
  // no other memory: no reducer, no Set or Map, no memo kept for the life of the screen, one store (the outbox's view)
  assert.doesNotMatch(COLUMN, /\buseReducer\b/)
  // (a named module constant, checked below, and a one-line dedupe of a list in a draw are values, not memory)
  assert.doesNotMatch(COLUMN.replace(/^const \w+ = new (Set|Map)\(/gm, '').replace(/\[\.\.\.new Set\(/g, ''), /\bnew (Weak)?(Set|Map)\b/)
  assert.doesNotMatch(COLUMN, /use(Memo|Callback)\([\s\S]{0,400}?,\s*\[\s*\]\s*\)/, 'no memo or callback kept for the life of the screen')
  assert.equal([...COLUMN.matchAll(/\buseSyncExternalStore\(/g)].length, 1)
  assert.match(COLUMN, /useSyncExternalStore\(outbox \? outbox\.subscribe : NO_SUBSCRIBE, outbox \? outbox\.snapshot : \(\) => NO_ITEMS\)/)
  // browser storage: only the read mark of a late answer (LateNotice), never a record of what was sent
  assert.ok([...COLUMN.matchAll(/\b(localStorage|sessionStorage)\b/g)].every(m => componentAt(m.index) === 'LateNotice'), 'storage only in LateNotice')
  assert.match(COLUMN, /'kalmex\.result\.seen\.' \+ receipt/)
  assert.doesNotMatch(COLUMN, /\b(globalThis|window\.\w+\s*=)/)
  // module level: only the named constants
  const top = [...COLUMN.matchAll(/^(?:export )?(const|let|var) (\w+)/gm)]
  assert.deepEqual(top.filter(m => m[1] !== 'const').map(m => m[2]), [], 'no module variable')
  assert.deepEqual([...new Set(top.map(m => m[2]))].sort(), Object.keys(MODULE_NAMES).sort())
  // no fact of an item read in the column: its status, end, receipt or budget come only through a look
  // (`row.late` is a column row whose answer is drawn late, requestState.columnRows: not an item)
  // rows/OpenItemsLine.jsx draws the open-items record the server keeps (kalmex_private.open_item_answers),
  // never an outbox item, so its `item.status` is that record's field and is left out of this rule
  const outboxSource = COLUMN.replace(/\/\/ ==== rows\/OpenItemsLine\.jsx\n[\s\S]*?(?=\n\/\/ ==== |$)/, '')
  assert.notEqual(outboxSource, COLUMN, 'the open items line is in the screen source')
  assert.doesNotMatch(outboxSource, /(?<!\brow)\.(status|end|confirmed|witnessed|late|posts|spentMs|streak|nextAt|reason)\b/)
})

test('the look gives every posting control the column draws: the column has no default list of buttons', () => {
  for (const control of ['chat2-retry"', 'chat2-stop"']) {
    const at = COLUMN.indexOf(`data-testid="${control}`)
    assert.ok(at > 0, control)
    const guard = COLUMN.slice(Math.max(0, at - 900), at)
    assert.match(guard, /\.buttons\.includes\('(retryRequest|stop)'\)/, `${control} is drawn from a look's buttons`)
  }
})
