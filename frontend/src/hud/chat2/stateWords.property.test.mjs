// S18 - WORK-HANDOFF-S1-FIX3, the main guard of the work's state words (the orchestrator's ruling after
// CHECK-S1-FIX2.md H-B2; engineering rules 16, 17 and 31). Not a text search: the REAL chat screen (the column with its
// runtime, rendered by the test renderer) is fed generated records and driven through the screen's events, and after
// every step each request's row must show exactly the state words that workState.js stateOf gives for ITS OWN record,
// once each, and the screen nothing else of them. The records are generated from a fixed list of seeds (a failure names
// its seed and steps), the events are the ones that ever made a state word up in the browser:
//
//   stop     Stop pressed on an answer being written, its route answering in any way: held (the slow route), answered
//            while the record still runs, dropped, refused
//   tick     the clock moves (the screen's Date reads the test's clock, so a timer in a component moves with it)
//   record   the stream records the stop request (Stopping), the stopped answer, or the result
//   second   another request opens beside it (a row must never show another request's state)
//   reload   a new screen reads the same stream from its start, with the same browser storage
// browser  every browser input the chat screen reads (S18 - WORK-HANDOFF-S1-FIX4, CHECK-S1-FIX3.md H-B4): the stream's
//            connection drops and comes back (the screen reconnecting), the browser goes offline and online, the
//            viewport changes width (phone and computer), the tab is hidden and shown, the wheel and the pointer move.
//            The last test reads every module the chat screen loads for the browser inputs it reads and fails on one
//            this generator does not drive, so a new input cannot hide from the property
//
// The stream state is read-only in this build (requestState.js): a component that writes a record, by any spelling,
// throws here. The state words are read from the words files, never written in this test.
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync, statSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { browserEnv, byTestId, chatScreen, feed, fold, memoryStorage } from './deliveryFakes.mjs'
import { ev, received, routing, words } from './eventFakes.mjs'
import { applyEvent, columnRows, initialState, reduce, withCharge } from './requestState.js'
import { stateOf } from './workState.js'

const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })

const en = { ...JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8')),
  ...JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8')) }
const wordOf = (key) => String(en[key]).trim().replace(/[\s:.…]+$/, '')
// the state words the chat's row can show, from the words files through the keys stateOf answers with (never written
// here; S18 - WORK-HANDOFF-S4: the one table of every screen, workState.js; Done and Failed are no word of the chat's
// work line: the answer and the failed card stand for them)
const KEYS = ['hud.work.state.queued', 'hud.work.state.planning', 'hud.work.state.running', 'hud.work.state.waiting_approval',
  'hud.work.state.waiting_info', 'hud.work.state.paused', 'hud.work.state.stopping', 'hud.work.state.stopped']
const WORDS = KEYS.map(wordOf)
const escape = (w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const count = (text, word) => (text.match(new RegExp(`(?<![\\w-])${escape(word)}(?![\\w-])`, 'g')) || []).length
const textIn = (node) => (node === null || node === undefined ? '' : typeof node === 'string' ? node
  : Array.isArray(node) ? node.map(textIn).join(' ') : (node.children || []).map(textIn).join(' '))

// ------------------------------------------------------------------ generated records

function random(seed) {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6D2B79F5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}
const pick = (r, list) => list[Math.floor(r() * list.length)]
// the states of the one schema (the registry's stores.json, work.items `states`; S18 - WORK-HANDOFF-S4-FIX2): every
// open one (running weighted, the common case) and every finished one
const SCHEMA = JSON.parse(readFileSync(new URL('../../../../backend/services/registry/stores.json', import.meta.url), 'utf8'))
  .items['work.items'].states
const UNFINISHED = [...SCHEMA.open, 'running', 'running']
const FINISHED = [...SCHEMA.finished]
const ANSWER_OF = { done: 'result', stopped: 'stopped', failed: 'failed' }

/** The world one scenario writes: its frames so far (the stream's), and the records' own words. */
function world(r) {
  let seq = 0
  let n = 0
  const frames = []
  const texts = []
  const next = () => (seq += 1)
  const own = (t) => { texts.push(t); return t }
  function request() {
    n += 1
    const rid = `q${n}`
    const wid = `w${n}`
    const out = [received(next(), rid, own(`Question ${n} about the harbour`))]
    if (r() < 0.4) {                                     // an answer being written: the one thing with a Stop
      out.push(words(rid, 0, own(`Words ${n} about the harbour so far`)))
      return { rid, wid: null, frames: out }
    }
    if (r() < 0.2) {
      out.push(ev(next(), 'request.outcome', rid, { outcome: 'answer', routing: routing() }))
      out.push(ev(next(), 'answer.committed', rid, { kind: 'answer', text: own(`Plain reply ${n}.`), text_chars: 14, notes: [],
        links: [], outputs: [], option: '', cost_usd: null }))
      out.push(ev(next(), 'request.state', rid, { state: 'answered' }))
      return { rid, wid: null, frames: out }
    }
    out.push(ev(next(), 'request.outcome', rid, { outcome: 'delegate', routing: routing() }))
    out.push(ev(next(), 'ack.committed', rid, { text: own(`Kalmex will look at item ${n}.`) }))
    out.push(ev(next(), 'work.created', rid, { work_item_id: wid, kind: pick(r, ['think', 'quick', 'long']),
      title: own(`Item ${n} task`), executor: 'inline' }))
    out.push(ev(next(), 'request.state', rid, { state: 'working' }))
    const finished = r() < 0.3
    const state = finished ? pick(r, FINISHED) : pick(r, UNFINISHED)
    out.push(ev(next(), 'work.state', rid, { work_item_id: wid, state, stopping: r() < 0.3, executor: 'inline' }))
    if (finished && r() < 0.8) out.push(...ending(rid, wid, state))
    return { rid, wid, frames: out }
  }
  function ending(rid, wid, state) {
    const kind = ANSWER_OF[state]
    const text = own(`The ${kind} words of ${rid}.`)
    return [ev(next(), 'answer.committed', rid, { kind, text, text_chars: text.length, notes: [], links: [], outputs: [],
      option: '', cost_usd: 0.001, cost_basis: 'measured', written_by: 'work', work_item_id: wid, reply_to_seq: 1 }),
    ev(next(), 'work.state', rid, { work_item_id: wid, state, stopping: state === 'stopped', executor: 'inline' }),
    ev(next(), 'request.state', rid, { state: state === 'failed' ? 'failed' : state === 'stopped' ? 'stopped' : 'done' })]
  }
  return {
    frames, texts, request, next,
    stopping: (rid, wid) => [ev(next(), 'work.state', rid, { work_item_id: wid, state: 'running', stopping: true, executor: 'inline' })],
    ending,
  }
}

// ------------------------------------------------------------------ the check: every row, its own record

// what the scenarios reached, so the property is never true for want of cases
const REACHED = { stops: 0, heldStops: 0, rowsChecked: 0, twoRows: 0, reloads: 0, ticks: 0, words: {},
  offline: 0, checkedOffline: 0, viewport: 0, phone: 0, visibility: 0, checkedHidden: 0, drops: 0, reconnecting: 0, pointer: 0 }

function check(s, w, where) {
  const state = fold(s.received ? s.received() : w.frames)
  const strip = (text) => w.texts.reduce((t, own) => t.split(own).join(' '), text)
  const total = Object.fromEntries(WORDS.map(x => [x, 0]))
  for (const row of byTestId(s.ui, 'chat2-request')) {
    if (row.props['data-outbox'] === 'true') continue
    const rid = row.props['data-request-id']
    const life = stateOf(state, rid)
    const want = Object.fromEntries(WORDS.map(x => [x, 0]))
    if (life.stopped) want[wordOf(life.stopped)] += 1          // open work of an earlier version says no state: nothing runs it
    const seen = strip(textIn(row))
    const got = Object.fromEntries(WORDS.map(x => [x, count(seen, x)]))
    assert.deepEqual(got, want, `${where}: row ${rid} shows state words that are not its own record's ` +
      `(record: work ${JSON.stringify(state.work[state.requests[rid]?.workItemId] || null)}, request state ` +
      `${state.requests[rid]?.state}, answer ${state.requests[rid]?.answer?.kind || 'none'})`)
    for (const x of WORDS) total[x] += want[x]
    REACHED.rowsChecked += 1
    for (const x of WORDS) if (want[x]) REACHED.words[x] = (REACHED.words[x] || 0) + 1
  }
  if (byTestId(s.ui, 'chat2-request').length > 1) REACHED.twoRows += 1
  if (byTestId(s.ui, 'chat2-stop').some(b => b.props.disabled)) REACHED.heldStops += 1
  if (byTestId(s.ui, 'chat2-reconnecting').length) REACHED.reconnecting += 1
  if (s.env && s.env.navigator.onLine === false) REACHED.checkedOffline += 1
  if (s.env && s.env.hidden) REACHED.checkedHidden += 1
  const all = strip(textIn(s.ui.toJSON()))
  for (const x of WORDS) assert.equal(count(all, x), total[x], `${where}: "${x}" is drawn outside the rows that own it`)
}

const STOP_ROUTES = ['hang', 'running', 'drop', 'refused']
function stopRoute(kind) {
  if (kind === 'hang') return () => 'hang'
  if (kind === 'drop') return () => 'drop'
  if (kind === 'refused') return () => ({ status: 409, body: { detail: 'not now' } })
  return () => ({ status: 200, body: { state: 'running', stopping: true } })
}

const WIDTHS = [390, 430, 768, 1366, 1920]

async function scenario(seed) {
  const r = random(seed)
  const w = world(r)
  const route = pick(r, STOP_ROUTES)
  const env = browserEnv({ width: pick(r, WIDTHS) })
  const storage = memoryStorage()
  const stream = feed()
  // what each screen read of the stream, chunk by chunk: its record is the stream up to there (a connection that
  // dropped keeps the screen on the last record it read until it reads again)
  const chunks = []
  let disconnected = false
  const push0 = stream.push
  stream.push = (frames) => { chunks.push(frames); push0(frames) }
  const reading = (screen) => ({
    push: stream.push, drop: stream.drop,
    response: (signal) => {
      if (disconnected) throw new TypeError('network error')
      const got = stream.response(signal)
      const reader = got.body.getReader()
      let n = 0
      return { ...got, body: { getReader: () => ({ read: async () => {
        const x = await reader.read()
        if (x.value) { n += 1; screen.read = Math.max(screen.read, n) }
        return x
      } }) } }
    },
  })
  stream.push([{ type: 'ready', after: 0 }])
  const open = async () => {
    const seen = { read: 0 }
    const screen = await chatScreen({ onStop: stopRoute(route), clockedDate: true, stream: reading(seen), ready: false,
      storage, browser: env, phone: env.width < 768 })
    screen.received = () => chunks.slice(0, seen.read).flat()
    screen.env = env
    if (env.width < 768) REACHED.phone += 1
    return screen
  }
  let s = await open()
  OPEN.push(s)
  const steps = []
  const push = async (frames) => { w.frames.push(...frames); await s.push(frames) }
  const items = []
  const add = async () => { const q = w.request(); items.push(q); await push(q.frames) }
  await add()
  if (r() < 0.6) await add()
  check(s, w, `seed ${seed}, start`)
  const count = 4 + Math.floor(r() * 6)
  for (let i = 0; i < count; i += 1) {
    const event = pick(r, ['stop', 'stop', 'stop', 'tick', 'tick', 'record', 'second', 'reload', 'offline', 'viewport',
      'visibility', 'drop', 'pointer'])
    steps.push(event)
    const where = `seed ${seed}, steps ${steps.join(' > ')} (stop route ${route}, width ${env.width}, ` +
      `${env.navigator.onLine ? 'online' : 'offline'}, ${env.hidden ? 'hidden' : 'shown'})`
    const state = fold(w.frames)
    const running = items.filter(q => q.wid && state.work[q.wid] && !state.requests[q.rid]?.answer &&
      ['queued', 'planning', 'running', 'waiting_approval', 'waiting_info'].includes(state.work[q.wid].state))
    if (event === 'stop') {
      const buttons = byTestId(s.ui, 'chat2-stop').filter(b => !b.props.disabled)
      if (buttons.length) {
        await s.click('chat2-stop', byTestId(s.ui, 'chat2-stop').indexOf(pick(r, buttons)))
        REACHED.stops += 1
      }
      await s.pass(pick(r, [0, 1000, 4000]))
    } else if (event === 'tick') {
      await s.pass(pick(r, [500, 5000, 14000, 16000, 31000, 61000]))
      REACHED.ticks += 1
    } else if (event === 'record' && running.length) {
      const q = pick(r, running)
      const kind = pick(r, ['stopping', 'stopped', 'done'])
      await push(kind === 'stopping' ? w.stopping(q.rid, q.wid) : w.ending(q.rid, q.wid, kind))
    } else if (event === 'second') {
      await add()
    } else if (event === 'reload') {
      await s.unmount()
      OPEN.splice(OPEN.indexOf(s), 1)
      s = await open()
      OPEN.push(s)
      REACHED.reloads += 1
    } else if (event === 'offline') {
      env.offline(env.navigator.onLine)
      await s.settle()
      REACHED.offline += 1
    } else if (event === 'viewport') {
      env.resize(pick(r, WIDTHS.filter(x => x !== env.width)))
      await s.settle()
      REACHED.viewport += 1
    } else if (event === 'visibility') {
      env.hide(!env.hidden)
      await s.settle()
      REACHED.visibility += 1
    } else if (event === 'drop') {
      disconnected = true
      stream.drop()
      await s.pass(3100)
      disconnected = false
      REACHED.drops += 1
    } else if (event === 'pointer') {
      env.wheel()
      env.mouseup()
      env.drag()
      await s.settle()
      REACHED.pointer += 1
    }
    check(s, w, where)
  }
}

const SEEDS = Array.from({ length: 60 }, (_, i) => 1009 + i * 7919)

test('every row shows the state words of its own record, and only those, through every screen event (60 generated scenarios)',
  async () => {
    for (const seed of SEEDS) {
      await scenario(seed)
      while (OPEN.length) await OPEN.pop().unmount()
    }
    // every event and every state word was reached (a scenario list that never pressed Stop proves nothing)
    console.log('state words property test reached:', JSON.stringify(REACHED))
    assert.ok(REACHED.stops >= 15 && REACHED.heldStops >= 10 && REACHED.twoRows >= 20 && REACHED.reloads >= 5 &&
      REACHED.ticks >= 10, JSON.stringify(REACHED))
    // every browser input was driven, and the rows were checked under it
    assert.ok(REACHED.offline >= 10 && REACHED.checkedOffline >= 10 && REACHED.viewport >= 10 && REACHED.phone >= 10 &&
      REACHED.visibility >= 10 && REACHED.checkedHidden >= 10 && REACHED.drops >= 10 && REACHED.reconnecting >= 5 &&
      REACHED.pointer >= 10, JSON.stringify(REACHED))
    assert.ok((REACHED.words[wordOf('hud.work.state.stopped')] || 0) >= 5, JSON.stringify(REACHED))
  })

// ------------------------------------------------------------------ the read-only stream state

test('the stream state and its rows are read-only: every write outside the reducer throws, whatever its spelling', () => {
  let w
  let q = { wid: null }
  for (let seed = 1; !q.wid; seed += 1) { w = world(random(seed)); q = w.request() }
  let state = initialState()
  for (const f of q.frames) state = reduce(state, f).state
  state = applyEvent(state, ev(w.next(), 'work.state', 'q1', { work_item_id: 'w1', state: 'running', executor: 'inline' }))
  state = withCharge(state, 'q1', { recorded: false })
  const rows = columnRows(state)
  const work = state.work.w1
  const items = state.work
  const writes = {
    'a field': () => { work.stopping = true },
    'a bracket field': () => { work['stopping'] = true },
    'Reflect.set': () => { if (!Reflect.set(work, 'stopping', true)) throw new TypeError('refused') },
    'Object.assign': () => Object.assign(work, { stopping: true }),
    'delete': () => { delete work.state },
    'an alias of the work items': () => { items.w1 = { ...items.w1, stopping: true } },
    'Object.defineProperty': () => Object.defineProperty(state.requests.q1, 'state', { value: 'stopped' }),
    'an array of the state': () => { state.order.push('q9') },
    'a row\'s state words': () => { rows[0].stateWord = { stopped: 'hud.work.state.stopped' } },
    'inside a row\'s state words': () => { rows[0].stateWord.stopping = 'hud.work.state.stopping' },
    'the request a row holds': () => { rows[0].request.state = 'stopped' },
  }
  for (const [name, write] of Object.entries(writes)) assert.throws(write, TypeError, `a write by ${name} went through`)
  assert.equal(state.work.w1.stopping, false)
  assert.equal(rows[0].stateWord.stopping, null)
  // the reducer still makes a new state from the read-only one
  const next = applyEvent(state, ev(w.next(), 'work.state', 'q1', { work_item_id: 'w1', state: 'running', stopping: true,
    executor: 'inline' }))
  assert.equal(next.work.w1.stopping, true)
  assert.equal(state.work.w1.stopping, false)
})

// ------------------------------------------------------------------ no browser input hides from the generator

// Every browser input the chat screen can read, by what reads it, and the event of the generator above that drives it.
// A read of the browser that matches none of these fails the test below: a new input must be driven before it ships.
const INPUTS = [
  ['clock', 'tick', /^(?:Date|Date\.now|performance(?:\.now)?|setTimeout|setInterval|requestAnimationFrame|requestIdleCallback)$/],
  ['online', 'offline', /^(?:navigator\.onLine|event:online|event:offline)$/],
  // document.elementFromPoint: whether an opened result is really visible (useResultVisit.js); it marks the result as seen
  // and changes no record and no state word of a work
  ['viewport', 'viewport', /^(?:document\.elementFromPoint|innerWidth|innerHeight|window\.innerWidth|window\.innerHeight|matchMedia|window\.matchMedia|ResizeObserver|IntersectionObserver|devicePixelRatio|globalThis\.devicePixelRatio|getComputedStyle|globalThis\.getComputedStyle|event:resize|event:change)$/],
  ['visibility', 'visibility', /^(?:document\.hidden|document\.visibilityState|event:visibilitychange)$/],
  ['connection', 'drop', /^(?:fetch|WebSocket|EventSource)$/],
  ['storage', 'reload', /^(?:localStorage|sessionStorage|globalThis\.(?:local|session)Storage|indexedDB)$/],
  ['pointer', 'pointer', /^(?:window\.getSelection|document\.activeElement|event:(?:wheel|mouseup|mousedown|scroll|keydown|keyup|click|pointer\w+|focusout|focusin|selectionchange|dragenter|dragleave|dragover|drop))$/],
  ['ids', 'reload', /^(?:Math\.random|crypto(?:\.\w+)?)$/],
  // a draft card's Copy writes the clipboard on a click: the pointer event drives it, and it
  // reads nothing back (no record, no state word)
  ['clipboard', 'pointer', /^navigator\.clipboard$/],
  // the pages of a document given to a phone's share sheet on a press (shareFiles.js): no record, no state word
  ['share sheet', 'pointer', /^navigator\.(?:canShare|share)$/],
  // the AI state: a key or a model changed in another tab (storage), in this one (kalmex-ai-changed) or the page got
  // the focus back: the AI line is read again. It changes no record and no state word of a work.
  ['ai state read again', 'reload', /^event:(?:storage|kalmex-ai-changed|focus)$/],
  // the person is taken to the key page (an assign of the location): the page is left, and the chat is read again on return
  ['navigation', 'reload', /^window\.location$/],
  // which window stands over the chat (shell/places): the address and the browser's own history, read when the screen opens
  // and when the person goes back. It says what lies on top and changes no record and no state word of a work.
  ['places', 'reload', /^(?:location\.(?:state|key|pathname|search|hash)|globalThis\.history)$/],
  // a page the person asked to open (rows/OpenThis.jsx): a new tab gets its address, if the browser still allows one after
  // their press. The chat's own page stays where it is; it changes no record and no state word of a work.
  ['page opened', 'reload', /^(?:window\.open|document\.hasFocus|location\.replace)$/],
  // the question for a fact's new value (useFormExit.jsx): it holds the page while typed words are not saved, and changes
  // no record and no state word of a work
  ['unsaved words', 'reload', /^(?:history\.(?:pushState|state|back)|location\.(?:href|assign)|event:(?:beforeunload|popstate))$/],
]
// what reads no input: adding and removing listeners (their events are judged above), the page's own nodes and their
// changes (MutationObserver: the kit frames its own parts), a request's abort signal, and the configuration read once
// when the page loads (where the backend is)
const PLUMBING = /^(?:document\.fonts|document\.createRange|window\.dispatchEvent|MutationObserver|window\.(?:add|remove)EventListener|document\.(?:add|remove)EventListener|document\.(?:body|documentElement|getElementById|getElementsByTagName|querySelector|querySelectorAll|createElement|createElementNS|createTextNode)|globalThis\.document|event:abort|globalThis\.location|globalThis\.KALMEX_SELF_HOST)$/
const BROWSER = /\b(?:(window|document|navigator|globalThis|screen|location|history|visualViewport)\.([A-Za-z_]\w*)|(innerWidth|innerHeight|matchMedia|ResizeObserver|IntersectionObserver|MutationObserver|devicePixelRatio|getComputedStyle|localStorage|sessionStorage|indexedDB|performance|setTimeout|setInterval|requestAnimationFrame|requestIdleCallback|fetch|WebSocket|EventSource|BroadcastChannel|Notification|crypto|Date)\b|(Math\.random))/g

const HERE = dirname(fileURLToPath(import.meta.url))
const strip = (text, strings) => text.replace(/\/\*[\s\S]*?\*\/|\/\/[^\n]*/g, ' ')
  .replace(/(['"`])(?:\\.|(?!\1)[^\\])*\1/g, m => (strings ? m : `${m[0]}${' '.repeat(m.length - 2)}${m[0]}`))

/** The modules the chat screen loads, from ChatScreen.jsx through relative imports (the interface kit aside: it is a
 *  stand-in in this test and draws no record). */
function screenModules() {
  const seen = new Set()
  const todo = [resolve(HERE, 'ChatScreen.jsx')]
  while (todo.length) {
    const file = todo.pop()
    if (seen.has(file)) continue
    seen.add(file)
    const code = strip(readFileSync(file, 'utf8'), true)
    for (const m of code.matchAll(/(?:\bfrom\s*|\bimport\s*\(?\s*)(['"])(\.{1,2}\/[^'"]+)\1/g)) {
      const base = resolve(dirname(file), m[2])
      const found = [base, `${base}.js`, `${base}.jsx`, `${base}.mjs`, resolve(base, 'index.js')]
        .find(f => existsSync(f) && statSync(f).isFile() && /\.(?:js|jsx|mjs)$/.test(f))
      if (found && !/[\\/]packages[\\/]kalmex-ui[\\/]/.test(found)) todo.push(found)
    }
  }
  return [...seen]
}

test('every browser input the chat screen reads is one the generator drives', () => {
  const unknown = []
  const reads = {}
  for (const file of screenModules()) {
    const text = readFileSync(file, 'utf8')
    const names = []
    for (const m of strip(text, false).matchAll(BROWSER)) names.push(m[1] ? `${m[1]}.${m[2]}` : m[3] || m[4])
    for (const m of strip(text, true).matchAll(/addEventListener\(\s*['"]([\w-]+)['"]/g)) names.push(`event:${m[1]}`)
    for (const name of names) {
      if (PLUMBING.test(name)) continue
      const input = INPUTS.find(([, , re]) => re.test(name))
      if (!input) unknown.push(`${file.slice(file.indexOf('src'))}: ${name}`)
      else reads[input[0]] = input[1]
    }
  }
  assert.deepEqual([...new Set(unknown)], [], 'the chat screen reads a browser input the property test does not drive: '
    + 'add it to the generator and to INPUTS')
  // the inputs found are the ones the scenarios drive (the first test asserts each event was reached)
  assert.ok(Object.keys(reads).length >= 6, JSON.stringify(reads))
})
