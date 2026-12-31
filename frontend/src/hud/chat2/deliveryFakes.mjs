// Fakes the delivery tests share: a clock the test moves, this browser's storage, a server, and the
// real chat column rendered with react-test-renderer over a stream the test feeds. Tests only; nothing here is built
// into the app.
import { NEW_PARTS, newParts } from './kitFakes.mjs'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'
import { initialState, reduce } from './requestState.js'
import { TEST_PERSON } from './eventFakes.mjs'
import { HTTP_ANSWERS } from './outgoing.js'
import { REACH_PATH } from '../../lib/serverReach.js'

const HERE_I_AM = { ok: true, status: 200 }          // the fake server answers also while the driven browser says offline

/** A clock the test moves. `sleep(ms, signal)` waits until the clock has passed ms (an aborted wait is dropped);
 *  `pass(ms)` moves the clock, waking every wait in time order; `next()` wakes the earliest wait. */
export function testClock({ settleTurns = 3 } = {}) {
  let t = 0
  const timers = []
  const sleep = (ms, signal) => new Promise(resolve => {
    const timer = { at: t + Math.max(0, ms || 0), resolve }
    timers.push(timer)
    if (signal) signal.addEventListener('abort', () => { const i = timers.indexOf(timer); if (i >= 0) timers.splice(i, 1) }, { once: true })
  })
  const settle = async () => { for (let i = 0; i < settleTurns; i += 1) await new Promise(r => setImmediate(r)) }
  let still = 0
  async function next() {
    await settle()                     // whatever is already under way ends before the clock moves
    if (!timers.length) return false
    timers.sort((a, b) => a.at - b.at)
    const timer = timers.shift()
    // a loop that keeps waking without the clock moving never ends: say so instead of spinning
    still = timer.at <= t ? still + 1 : 0
    if (still > 5000) throw new Error('a busy loop: 5000 waits woke without the clock moving')
    t = Math.max(t, timer.at)
    timer.resolve()
    await settle()
    return true
  }
  async function pass(ms) {
    const end = t + ms
    for (;;) {
      await settle()
      timers.sort((a, b) => a.at - b.at)
      if (!timers.length || timers[0].at > end) break
      await next()
    }
    t = end
    await settle()
  }
  return { now: () => t, sleep, settle, next, pass, timers, set: (v) => { t = v } }
}

/** This browser's storage, in memory. */
export function memoryStorage(seed = {}) {
  const data = new Map(Object.entries(seed))
  return {
    getItem: k => (data.has(k) ? data.get(k) : null), setItem: (k, v) => data.set(k, String(v)), removeItem: k => data.delete(k),
    key: i => [...data.keys()][i] ?? null, get length() { return data.size }, data,
  }
}

/** The route's own answer to a message. */
export const routeAnswer = (id, writer = 'started') => ({ request_id: id, seq: 1, replay: writer !== 'started', writer })

/** A server: `answer(n, body, path)` gives the n-th post's end: a status (its body is the route's answer, writer
 *  started), { status, body, retryAfter }, 'drop' (no answer), 'html' (a wifi sign-in page, 200) or 'hang' (never
 *  answers). */
export function server(answer) {
  const posts = []
  return {
    posts,
    request: async (path, init = {}) => {
      if (path === REACH_PATH) return HERE_I_AM
      const body = init.body ? JSON.parse(init.body) : null
      posts.push({ path, body })
      const got = answer(posts.length, body, path)
      if (got === 'drop') throw new TypeError('Failed to fetch')
      if (got === 'hang') return new Promise(() => {})
      if (got === 'html') return { status: 200, headers: { get: () => null }, json: async () => { throw new SyntaxError('Unexpected token <') } }
      const { status, body: out, retryAfter } = typeof got === 'number' ? { status: got } : got
      return { status, headers: { get: (h) => (h.toLowerCase() === 'retry-after' && retryAfter !== undefined ? String(retryAfter) : null) },
        json: async () => (out !== undefined ? out : routeAnswer(body && body.id)) }
    },
  }
}

// the events come from the one contract-valid fake: it refuses an event the screen would ignore
export { ev, received } from './eventFakes.mjs'
export const fold = (frames, s = initialState()) => frames.reduce((x, f) => reduce(x, f).state, s)

// ------------------------------------------------------------------ the real column

const require = createRequire(import.meta.url)
const root = fileURLToPath(new URL('../../..', import.meta.url))
// the shell's words and the column's own text file, when there is one
const OWN_WORDS = new URL('./locales/en.json', import.meta.url)
const en = { ...JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8')),
  ...(existsSync(OWN_WORDS) ? JSON.parse(readFileSync(OWN_WORDS, 'utf8')) : {}) }
const KIT = ['Data', 'Label', 'Choice', 'Button', 'Cluster', 'Dialog', 'Picture', 'Field', 'Hint', 'Note', 'Stack', 'Table', 'TableRow', 'Text', 'Window', 'IconButton',
  'Popover', 'Menu', 'MenuItem', 'MenuFold', 'DocumentLink', 'SectionHead', 'Chip', 'Bar', 'SideScroll', 'DoneLight', 'FlowChart', 'Icon', 'FormRow',
  'DayRow', 'HourRow', 'ValueLine', 'SwitchRow', 'QuietButton', 'WindowFoot', 'Picks', 'Pick', 'Segments', 'Segment', 'Guide', 'GuideStep', 'GuideCopy']
let bundled = null

async function bundle() {
  if (bundled) return bundled
  bundled = await build({
    stdin: { resolveDir: root, loader: 'js', contents: "export { default as ChatColumn, ChatScreen } from './src/hud/chat2/ChatScreen.jsx'; export { useChatRuntime } from './src/hud/chat2/useChatRuntime.js'; export { LiveProvider } from './src/live/useLive.js'; export { ChatKeep } from './src/hud/chat2/chatKeep.js'; export { setWorkspace } from './src/lib/workspace.js'" },
    loader: { '.css': 'empty' },
    bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'],
    plugins: [{ name: 'fakes', setup(b) {
      b.onResolve({ filter: /^react-i18next$|^@kalmex\/ui\/react$/ }, a => ({ path: a.path, namespace: 'fake' }))
      b.onLoad({ filter: /.*/, namespace: 'fake' }, a => ({ loader: 'js', contents: a.path === 'react-i18next'
        ? `const en = ${JSON.stringify(en)};
           export function useTranslation() { return { t: (k, o = {}) => {
             const v = en[k] ?? (o.count !== undefined ? en[k + (o.count === 1 ? '_one' : '_other')] : undefined) ?? o.defaultValue ?? k
             return String(v).replace(/{{(\\w+)}}/g, (_, n) => (o[n] ?? '')) } } }`
        : `import { createElement } from 'react'
           const part = (tag, name) => ({ children, variant, compact, label, as, title, onClose, ...rest }) =>
             createElement(as || tag, { ...rest, 'data-kit': name }, title ? createElement('h2', null, title) : null, label || null, children)
           export const useKalmex = () => ({ toast: () => {} })
           ${newParts}
           ${KIT.filter(n => !NEW_PARTS.includes(n)).map(n => `export const ${n} = part(${n === 'Button' ? "'button'" : n === 'Field' ? "'input'" : n === 'Data' ? "'bdi'" : "'div'"}, '${n}')`).join('\n')}` }))
    } }],
  })
  return bundled
}

/** The real backend client (its shared modules import without file endings, so it is bundled first). */
export async function loadBackendClient() {
  const out = await build({ entryPoints: [fileURLToPath(new URL('../../shell/backend/backendClient.js', import.meta.url))],
    bundle: true, write: false, format: 'esm', platform: 'neutral', logLevel: 'silent' })
  return import('data:text/javascript;base64,' + Buffer.from(out.outputFiles[0].text).toString('base64'))
}

/** The real chat screen (ChatScreen.jsx with its own runtime), built for node with fake translations and kit parts. */
/** The browser a screen reads, driven by the test (for the state-word property test): online
 *  or offline (`navigator.onLine` and the window's online and offline events), the viewport (`innerWidth`,
 *  `innerHeight`, `matchMedia`, resize), tab visibility (`document.hidden`, `visibilityState`, visibilitychange), the
 *  pointer and wheel (window and document events, the selection). Each setter changes the value and sends the event. */
export function browserEnv({ width = 1366, height = 768 } = {}) {
  const win = new EventTarget()
  const doc = new EventTarget()
  const env = {
    navigator: { onLine: true }, width, height, win, doc, hidden: false,
    offline: (off) => { env.navigator.onLine = !off; win.dispatchEvent(new Event(off ? 'offline' : 'online')) },
    resize: (w, h = env.height) => { env.width = w; env.height = h; win.dispatchEvent(new Event('resize')) },
    hide: (hidden) => { env.hidden = hidden; doc.dispatchEvent(new Event('visibilitychange')) },
    wheel: () => win.dispatchEvent(Object.assign(new Event('wheel'), { deltaY: 120 })),
    mouseup: () => doc.dispatchEvent(new Event('mouseup')),
    drag: () => {
      const files = { types: ['Files'], files: [] }
      for (const type of ['dragenter', 'dragover', 'dragleave', 'dragenter', 'drop']) {
        win.dispatchEvent(Object.assign(new Event(type, { cancelable: true }), { dataTransfer: files }))
      }
    },
  }
  return env
}

function browserGlobals(env) {
  const doc = env.doc
  const document = {
    get hidden () { return env.hidden }, get visibilityState () { return env.hidden ? 'hidden' : 'visible' },
    addEventListener: doc.addEventListener.bind(doc), removeEventListener: doc.removeEventListener.bind(doc),
    dispatchEvent: doc.dispatchEvent.bind(doc), body: null, activeElement: null, documentElement: null,
    getElementById: () => null, querySelector: () => null, querySelectorAll: () => [],
  }
  const width = (q) => { const m = /\((max|min)-width:\s*(\d+)px\)/.exec(q || ''); return m ? (m[1] === 'max' ? env.width <= +m[2] : env.width >= +m[2]) : false }
  return {
    navigator: env.navigator, document,
    addEventListener: env.win.addEventListener.bind(env.win), removeEventListener: env.win.removeEventListener.bind(env.win),
    dispatchEvent: env.win.dispatchEvent.bind(env.win),
    getSelection: () => ({ isCollapsed: true, anchorNode: null, toString: () => '', rangeCount: 0 }),
    getComputedStyle: () => ({ overflowY: 'visible', getPropertyValue: () => '' }),
    matchMedia: (q) => ({ get matches () { return width(q) }, media: q, addEventListener () {}, removeEventListener () {},
      addListener () {}, removeListener () {} }),
  }
}

// `globals`: more of the page's globals for one screen (a clipboard and the page's address, for Share's Copy link)
export async function loadColumn(storage, { document, all = false, date = Date, browser = null, globals = {} } = {}) {
  const out = await bundle()
  const context = vm.createContext({ module: { exports: {} }, require, console, Date: date, JSON, Promise, Math, setTimeout, clearTimeout,
    TextEncoder, TextDecoder, AbortController, AbortSignal, DOMException, URL, crypto: { randomUUID: () => `id-${Math.random().toString(16).slice(2)}` },
    navigator: { onLine: true }, localStorage: storage, performance, document, process: { env: {} },
    ...(browser ? browserGlobals(browser) : {}), ...globals })
  if (browser) {
    // the window is the global itself, as in a browser; its size reads the test's viewport
    context.window = context
    Object.defineProperty(context, 'innerWidth', { get: () => browser.width })
    Object.defineProperty(context, 'innerHeight', { get: () => browser.height })
  }
  context.exports = context.module.exports
  vm.runInContext(out.outputFiles[0].text, context)
  if (globals.testWorkspace) context.module.exports.setWorkspace(globals.testWorkspace)
  return all ? context.module.exports : context.module.exports.ChatColumn
}

/** A stream the test feeds: `push(frames)`; every reader of it (one per screen) gets every frame. */
export function feed() {
  const readers = new Set()
  const sent = []
  const push = (frames) => {
    const bytes = new TextEncoder().encode(frames.map(f => `data: ${JSON.stringify(f)}\n\n`).join(''))
    sent.push(bytes)
    for (const r of readers) r.give(bytes)
  }
  const response = (signal) => {
    const queue = [...sent]
    let wake = null
    let cut = null
    let dropped = false
    const reader = {
      give: (bytes) => { queue.push(bytes); if (wake) { const w = wake; wake = null; w() } },
      // the connection drops: the read in flight, or the next one, fails
      drop: () => { dropped = true; readers.delete(reader); if (cut) { const c = cut; cut = null; c(new TypeError('network error')) } },
    }
    readers.add(reader)
    return { ok: true, status: 200, body: { getReader: () => ({ read: () => new Promise((resolve, reject) => {
      if (dropped) return reject(new TypeError('network error'))
      const give = () => resolve({ value: queue.shift(), done: false })
      if (queue.length) return give()
      wake = give
      cut = reject
      if (signal) signal.addEventListener('abort', () => { readers.delete(reader); reject(new Error('aborted')) })
    }) }) } }
  }
  /** Every open connection drops; the screens reconnect and read the stream again. */
  const drop = () => { for (const r of [...readers]) r.drop() }
  return { push, response, drop }
}

/** The backend of a screen: posts go to `post(n, body)` (n counts the posts to /requests, of every screen sharing
 *  `shared`), Stop to `stop(n)`. */
const EMPTY_MODELS = { kinds: [], models: [], providers: [] }

export function screenBackend({ post, stop = () => 200, stream = feed(), shared = null }) {
  const posts = shared || []
  const backend = {
    json: async (path) => (path === '/history/resume?compact=true' ? { thread: { id: 'c1' } } : {}),
    request: async (path, init = {}) => {
      if (path === REACH_PATH) return HERE_I_AM
      if (path.includes('/stream')) return stream.response(init.signal)
      if (path.endsWith('/warm')) return { status: 204 }
      // the quick select's read of the model setting (GET /models) is not a message post
      if (/^\/models(\?|$)/.test(path) && !init.method) return { status: 200, ok: true, headers: { get: () => null }, json: async () => EMPTY_MODELS }
      // the chat's pictures, read when it opens, are not a message post either
      if (path.endsWith('/pictures') && !init.method) return { status: 200, ok: true, headers: { get: () => null }, json: async () => [] }
      const body = init.body ? JSON.parse(init.body) : null
      posts.push({ path, body })
      const got = path.includes('/stop') ? stop(posts.length) : post(posts.filter(p => p.path.includes('/requests')).length, body)
      if (got === 'drop') throw new TypeError('Failed to fetch')
      const { status, body: out } = typeof got === 'number' ? { status: got } : got
      return { status, headers: { get: () => null }, json: async () => (out !== undefined ? out : path.includes('/stop') ? { ok: true } : routeAnswer(body && body.id)) }
    },
  }
  if (!shared) stream.push([{ type: 'ready', after: 0 }])
  return { backend, stream, posts }
}

export const byTestId = (ui, id) => ui.root.findAll(n => typeof n.type === 'string' && n.props['data-testid'] === id)
const textOf = (node) => (node === null ? '' : typeof node === 'string' ? node : Array.isArray(node) ? node.map(textOf).join(' ')
  : (node.children || []).map(textOf).join(' '))
export const shown = (ui) => textOf(ui.toJSON())

export async function render(ChatColumn, backend, delivery) {
  let ui
  await act(async () => { ui = create(React.createElement(ChatColumn, { backend, delivery, me: TEST_PERSON })) })
  return ui
}

export async function type(ui, words, clock) {
  const [input] = byTestId(ui, 'chat2-input')
  await act(async () => input.props.onChange({ target: { value: words } }))
  await act(async () => byTestId(ui, 'chat2-send')[0].props.onClick())
  await act(async () => clock.settle())
}

export const click = async (ui, testid, clock, at = 0) => {
  await act(async () => byTestId(ui, testid)[at].props.onClick())
  await act(async () => clock.settle())
}

export const pass = (clock, ms) => act(async () => clock.pass(ms))
export const settle = (clock) => act(async () => clock.settle())

// ------------------------------------------------------------------ one screen of the new chat

/** A route's error answer: `reply(409, 'already_answered')`; `code` for the decide route. */
export const reply = (status, reason, { code = false, retryAfter } = {}) =>
  ({ status, body: reason === undefined ? {} : code ? { detail: 'words', code: reason } : { detail: reason }, retryAfter })

/** The real column over a fake stream and server, for the outgoing item's tests. `onPost(body, n)`, `onStop(n)`,
 *  `onDecide(body, n)` give an answer: a status (2xx: the route's answer), `{ status, body, retryAfter }`, 'drop' (no
 *  answer), 'hang' (never answers) or 'html' (a 200 that is not the route's). */
export async function chatScreen({ onPost = () => 202, onStop = () => ({ status: 200, body: { ok: true } }),
  head, onDecide = () => ({ status: 200, body: { ok: true } }), onCharge = () => ({ recorded: false }), storage = null, budget,
  stream = feed(), calls = [], me = TEST_PERSON, clock = testClock(), ready = true, formats, harness = false, reader = null,
  clockedDate = false, onCreate = null, browser = null, phone, workspaceRole, onConnections, globals = {} } = {}) {
  // `clockedDate`: the screen's own Date (Date.now(), new Date()) reads the test's clock, so a timer in a component
  // and the outbox's waits move together (for the state-word property test)
  const date = clockedDate ? class ClockDate extends Date {
    constructor (...a) { if (a.length) super(...a); else super(clock.now()) }
    static now () { return clock.now() }
  } : Date
  const answerOf = (got, body) => {
    if (got === 'drop') throw new TypeError('Failed to fetch')
    if (got === 'hang') return new Promise(() => {})
    if (got === 'html') return { status: 200, headers: { get: () => null }, json: async () => { throw new SyntaxError('<html>') } }
    const { status, body: out, retryAfter } = typeof got === 'number' ? { status: got } : got
    return { status, headers: { get: h => (h.toLowerCase() === 'retry-after' && retryAfter !== undefined ? String(retryAfter) : null) },
      json: async () => (out !== undefined ? out : status >= 200 && status < 300 ? routeAnswer(body && body.id) : {}) }
  }
  const backend = {
    // The one read of a request's charge (GET /brain/v2/requests/{rid}/charge), counted
    json: async (path) => {
      if (path === '/history/resume?compact=true') return { thread: { id: 'c1' } }
      if (head && path === '/history/threads/c1?compact=true') return head
      if (onCreate && path === '/brain/v2/chats') return onCreate()
      if (path.endsWith('/charge')) { calls.push({ path, body: null, at: clock.now() }); return onCharge(path) }
      return {}
    },
    request: async (path, init = {}) => {
      if (path === REACH_PATH) return HERE_I_AM
      if (path.includes('/stream')) return stream.response(init.signal)
      if (path.endsWith('/warm')) return { status: 204, headers: { get: () => null }, json: async () => null }
      const body = init.body ? JSON.parse(init.body) : null
      calls.push({ path, body, at: clock.now() })
      const n = (part) => calls.filter(c => c.path.includes(part)).length
      if (path.includes('/stop')) return answerOf(await onStop(n('/stop')), body)
      if (path.includes('/decide')) return answerOf(await onDecide(body, n('/decide')), body)
      return answerOf(await onPost(body, n('/requests')), body)
    },
  }
  if (ready) stream.push([{ type: 'ready', after: 0 }])
  const delivery = { sleep: clock.sleep, now: clock.now, storage, online: () => new Promise(() => {}), offline: () => false,
    ...(budget ? { budget } : {}),
    // with a driven browser the outbox reads the same online and offline as the page
    ...(browser ? { offline: () => browser.navigator.onLine === false,
      online: () => new Promise(resolve => browser.win.addEventListener('online', () => resolve(), { once: true })) } : {}) }
  // `harness`: the screen over a runtime the test holds (`s.runtime()`), to open another chat while a press is held
  const live = { rt: null }
  let ChatColumn
  if (harness) {
    const parts = await loadColumn(storage || memoryStorage(), { all: true, date, browser, globals })
    ChatColumn = function Harness(props) {
      const rt = parts.useChatRuntime({ backend: props.backend, delivery: props.delivery, me: props.me })
      live.rt = rt
      return React.createElement(parts.ChatScreen, { runtime: rt, backend: props.backend, ...(props.formats ? { formats: props.formats } : {}) })
    }
    // `onCreate`: the server's making of a new chat, held by the test; the screen then keeps its drafts as in the shell
    if (onCreate) {
      const Child = ChatColumn
      ChatColumn = props => React.createElement(parts.ChatKeep, { scope: 'p:b' }, React.createElement(Child, props))
    }
    if (reader) {
      const Child = ChatColumn
      ChatColumn = props => React.createElement(parts.LiveProvider, { reader }, React.createElement(Child, props))
    }
  } else ChatColumn = await loadColumn(storage || memoryStorage(), { date, browser, globals })
  let ui
  let settingsWindow = null
  const render = () => React.createElement(ChatColumn, { backend, delivery, me, settingsWindow, workspaceRole, onConnections,
    ...(formats ? { formats } : {}), ...(phone !== undefined ? { phone } : {}) })
  await act(async () => { ui = create(render()) })
  await act(async () => clock.settle())
  const s = {
    ui, clock, calls, stream, backend, runtime: () => live.rt,
    settings: name => act(async () => { settingsWindow = name; ui.update(render()); await clock.settle() }),
    push: (frames) => act(async () => { stream.push(frames); await clock.settle() }),
    pass: (ms) => act(async () => clock.pass(ms)),
    settle: () => act(async () => clock.settle()),
    posts: (origin) => calls.filter(c => c.path.endsWith('/requests') && (origin === undefined || (c.body?.origin || 'person') === origin)),
    stops: () => calls.filter(c => c.path.includes('/stop')),
    decides: () => calls.filter(c => c.path.includes('/decide')),
    count: (testid) => byTestId(ui, testid).length,
    click: (testid, at = 0) => act(async () => { byTestId(ui, testid)[at].props.onClick(); await clock.settle() }),
    unmount: () => act(async () => ui.unmount()),
  }
  return s
}

/** An answer that has exactly this row's status and reason. */
export function answerFor(route, row, id = 'x1') {
  const calls = ['stop', 'decide', 'plan']
  const field = HTTP_ANSWERS.reason_field[route]
  if (row.status === 'none') return { status: null, body: null }
  if (row.status === '2xx') {
    const body = { 'writer started': routeAnswer(id, 'started'), 'writer alive': routeAnswer(id, 'alive'),
      'writer null': routeAnswer(id, null), object: { ok: true }, other: calls.includes(route) ? null : { ok: true } }[row.reason]
    return { status: 202, body }
  }
  const status = row.status === '5xx' ? 502 : row.status === 'other' ? 418 : row.status
  return { status, body: { [field]: row.reason === 'any' ? 'a reason nobody listed' : row.reason } }
}
