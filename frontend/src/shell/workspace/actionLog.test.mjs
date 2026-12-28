// The Action log: the window and the home screen's three lines drawn for real with
// react-test-renderer over a fake of the registry's one read (GET /background/actions, rows as reads.actions_done
// `screen` gives them). Kit parts and the business are stand-ins; nothing reaches a network.
//
//   rows     every line says what and its outcome in words ("not confirmed" is not "done"); opened, when, who allowed it,
//            its cost and its message; a blind row (a chat the person may not read) has no words, no link and no button
//   folds    rows of one kind and end are one line with a count; opened, each is read by its key
//   acts     only what the server says may be done has a button; after a press the row is read again and says what is now
//   filter   All, Done, Waiting, Failed or refused: each button asks the one read with its outcome, the counts stay
//   pages    thirty rows, then "Show more" asks the next page and appends it
//   empty    nothing yet is said plainly
//   lines    the home lines: waiting comes from the corner's waiting list, finished and failed from the log
import { NEW_PARTS, newParts } from '../../hud/chat2/kitFakes.mjs'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'
import { actionText } from '../../hud/chat2/actionText.js'

const require = createRequire(import.meta.url)
const root = fileURLToPath(new URL('../../..', import.meta.url))
const en = JSON.parse(readFileSync(new URL('../i18n/locales/en.json', import.meta.url), 'utf8'))
const KIT = ['Data', 'Field', 'Button', 'Bar', 'Chip', 'Cluster', 'Hint', 'Note', 'SectionHead', 'Stack', 'Table', 'TableRow', 'IconButton', 'List', 'Text',
  'Window', 'FormRow', 'Choice', 'MenuItem', 'Menu', 'Dialog', 'DocumentLink', 'QuietButton', 'WindowFoot']

const bundle = await build({
  stdin: { resolveDir: root, loader: 'js', contents: "export { LiveProvider } from './src/live/useLive.js'; export { ActionLogWindow } from './src/shell/workspace/ActionLogWindow.jsx'; export { ActionLines } from './src/hud/ActionLines.jsx'; export { WorkRecordProvider } from './src/hud/work/workRecord.js'; export { WorkLauncher } from './src/hud/work/WorkLauncher.jsx'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'],
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /^react-i18next$|^react-router-dom$|^@kalmex\/ui\/react$|lib\/kit\.js$|WorkspaceProvider\.jsx$|ui\/pieces\.jsx$|OpenRows\.jsx$/ },
      a => ({ path: a.path.split('/').pop(), namespace: 'fake' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, a => ({ loader: 'js', contents: a.path === 'react-i18next'
      ? `const en = ${JSON.stringify(en)};
         const t = (k, o = {}) => {
           const v = en[k] ?? (o.count !== undefined ? en[k + (o.count === 1 ? '_one' : '_other')] : undefined) ?? k
           return String(v).replace(/{{(\\w+)}}/g, (_, n) => (o[n] ?? '')) }
         const kept = { t }
         export function useTranslation() { return kept }`
      : a.path === 'WorkspaceProvider.jsx' ? 'export const useWorkspace = () => globalThis.__workspace'
        : a.path === 'pieces.jsx' ? 'export const Refusal = () => null; export const Problems = () => null'
        : a.path === 'react-router-dom' ? "export const useNavigate = () => to => globalThis.__went.push(to); export const useLocation = () => ({ pathname: '/', search: '', hash: '', state: null, key: 'default' }); export const useNavigationType = () => 'POP'"
        : a.path === 'OpenRows.jsx' ? 'export const ResultView = () => null'
          : `import { createElement } from 'react'
           export const MenuFold = ({ title, note, open, onToggle, icon, children, ...rest }) => createElement('li', { ...rest, 'data-kit': 'MenuFold' },
             createElement('button', { 'data-fold-button': '', onClick: () => onToggle(!open) }, title), note, children)
           const part = (tag, name) => ({ children, variant, compact, label, title, note, state, cols, head, stack, short, onBack, onClose, roll, ...rest }) =>
             createElement(tag, { ...rest, 'data-kit': name, 'data-label': label, 'data-title': typeof title === 'string' ? title : undefined, 'data-state': state },
               title && name === 'SectionHead' ? createElement('h3', null, title) : null, note ? createElement('i', null, note) : null, children)
           ${newParts}
           ${KIT.filter(n => !NEW_PARTS.includes(n)).map(n => `export const ${n} = part(${n === 'Button' || n === 'IconButton' ? "'button'" : n === 'DocumentLink' ? "'a'" : "'div'"}, '${n}')`).join('\n')}` }))
  } }],
})


function load(workspace) {
  const context = vm.createContext({ module: { exports: {} }, require, console, Date, JSON, Promise, Math, Intl, setTimeout,
    clearTimeout, URL, URLSearchParams, WeakSet, Object, __workspace: workspace, __went: [], AbortController, encodeURIComponent,
    localStorage: { getItem: () => null, setItem() {} } })
  context.globalThis = context
  context.exports = context.module.exports
  vm.runInContext(bundle.outputFiles[0].text, context)
  return context.module.exports
}
const words = node => (node.children || []).map(c => (typeof c === 'string' ? c : words(c))).join(' ')
const flush = () => act(async () => { for (let i = 0; i < 10; i++) await Promise.resolve() })

const at = '2026-12-13T09:00:00Z'
const row = (n, title, group, more = {}) => ({ id: `receipt:r${n}`, at, outcome: group === 'done' ? 'done' : group, state: group,
  group, readable: true, kind: 'record', title, mine: true, allowed_by: 'request', chat: `chat-${n}`, needs_you: false, key: `k${n}`, can: [],
  message: { chat: `chat-${n}`, request: `q${n}`, words: `Message ${n}` }, ...more })
const ROWS = [
  row(1, 'Created a task: call Dana', 'done'),
  row(2, 'Delete the old invoice mail', 'rejected', { state: 'rejected', allowed_by: 'nobody' }),
  row(3, 'Save a reply draft in Gmail', 'done', { kind: 'draft', allowed_by: 'approval', cost_usd: 0.0123 }),
  row(4, 'Sent mail to the supplier', 'not_confirmed', { outcome: 'unknown', state: 'unknown', allowed_by: 'not recorded' }),
  row(5, 'Remove the calendar block', 'waiting', { state: 'pending', needs_you: true, kind: 'approval' }),
  { at, outcome: 'done', state: 'done', group: 'done', readable: false, cost_usd: 0.5 },                  // blind
]
test('a kept fact needed no permission, so nothing is said about who gave it', () => {
  const fact = row(7, 'Opening hours: 9 to 17', 'done', { kind: 'kept', allowed_by: undefined })
  assert.equal(actionText('done', 'owner', fact).by, null)
  assert.equal(actionText('done', 'owner', { ...fact, kind: 'record', allowed_by: 'not recorded' }).by, 'unrecorded')
})
const COUNTS = { done: 3, waiting: 1, failed: 0, rejected: 1, not_confirmed: 1 }

function backendOf(pages, calls) {
  return { async request(url) {
    calls.push(url)
    const q = new URL(url, 'http://x').searchParams
    const page = pages(q.get('outcome'), Number(q.get('offset') || 0))
    return { ok: true, status: 200, json: async () => page }
  } }
}
const everything = (outcome, offset) => {
  const rows = ROWS.filter(r => !outcome || r.group === outcome)
  return { rows: rows.slice(offset, offset + 30), count: rows.length, counts: COUNTS, next_offset: null, needs_you: 1,
    finished_since: 2, failed_since: 1, cut: false }
}
const mount = (x, workspace, props = {}) => create(React.createElement(x.LiveProvider, { reader: null },
  React.createElement(x.ActionLogWindow, { onClose() {}, onBack() {}, ...props })))
const rowOf = (ui, id) => ui.root.find(n => n.props['data-kit'] === 'MenuFold' && n.props['data-action'] === id)
const shown = ui => ui.root.findAll(n => n.props['data-kit'] === 'MenuFold' && n.props['data-action'] !== undefined)
const buttons = node => node.findAll(n => n.type === 'button' && n.props['data-fold-button'] === undefined)
const press = async button => { await act(async () => { button.props.onClick({ preventDefault() {} }) }); await flush() }
const openAll = async ui => { for (const n of ui.root.findAll(n => n.type === 'button' && n.props['data-fold-button'] !== undefined)) await press(n) }

test('rows: what, outcome in words, who allowed it, cost, a link to its chat; a blind row has no words and no link', async () => {
  const calls = []
  const workspace = { workspace: { id: 'ws1', name: 'Bakery', role: 'owner' }, backend: backendOf(everything, calls) }
  const x = load(workspace)
  const opened = []
  let ui
  await act(async () => { ui = mount(x, workspace, { onOpenChat: (...place) => opened.push(place) }) })
  await flush()
  assert.equal(shown(ui).length, ROWS.length, 'one row per action')
  const word = (id) => words(rowOf(ui, id).find(n => n.props['data-kit'] === 'Chip' || n.props['data-testid'] === 'action-outcome')).trim()
  assert.equal(rowOf(ui, 'receipt:r1').findAll(n => n.props['data-kit'] === 'Chip').length, 0)
  assert.ok(rowOf(ui, 'receipt:r5').findAll(n => n.props['data-kit'] === 'Chip').length)
  assert.equal(word('receipt:r1'), en['ws.actions.state.done'])
  assert.equal(word('receipt:r2'), en['ws.actions.state.rejected'])
  assert.equal(word('receipt:r4'), en['ws.actions.state.unknown'], 'an unconfirmed action is "not confirmed", never done')
  assert.notEqual(word('receipt:r4'), en['ws.actions.state.done'])
  assert.equal(word('receipt:r5'), en['ws.actions.state.pending'])
  await openAll(ui)
  assert.match(words(rowOf(ui, 'receipt:r3')), /Save a reply draft in Gmail/)
  assert.match(words(rowOf(ui, 'receipt:r3')), new RegExp(en['ws.actions.by.approval']))
  assert.match(words(rowOf(ui, 'receipt:r3')), /Cost/)
  assert.match(words(rowOf(ui, 'receipt:r4')), new RegExp(en['ws.actions.by.unknown']))
  const links = ui.root.findAll(n => n.type === 'a' && n.props['data-testid'] === 'action-open-chat')
  assert.equal(links.length, 5, 'the five readable rows have a link, the blind one has none')
  assert.equal(links[0].props.href, '/chat?open=chat-1&request=q1')
  await press(links[0])
  assert.deepEqual(opened, [['chat-1', 'q1']], 'the chat opens at the message')
  const blind = shown(ui).find(n => !n.props['data-action'])
  assert.match(words(blind), new RegExp(en['ws.actions.blind']))
  assert.equal(buttons(blind).length + blind.findAllByType('a').length, 0)
  assert.equal(calls.length, 1, 'read once')
  assert.match(calls[0], /^\/background\/actions\/visit[?]/)
})

test('filter: each button asks the one read with its outcome and the counts of every outcome stay', async () => {
  const calls = []
  const workspace = { workspace: { id: 'ws1', name: 'Bakery', role: 'owner' }, backend: backendOf(everything, calls) }
  const x = load(workspace)
  let ui
  await act(async () => { ui = mount(x, workspace, {}) })
  await flush()
  const choice = () => ui.root.find(n => n.props['data-kit'] === 'Choice')
  assert.deepStrictEqual([...choice().props.options.map(o => o.label)], ['All (6)', 'Done (3)', 'Waiting (1)', 'Failed (0)', 'Rejected (1)', 'Not confirmed (1)', 'Needs your attention (1)'])
  await act(async () => { choice().props.onChange('rejected') })
  await flush()
  assert.match(calls.at(-1), /outcome=rejected/)
  assert.equal(calls.filter(path => path.includes('/visit')).length, 1)
  assert.equal(shown(ui).length, 1)
  assert.deepStrictEqual([...choice().props.options.map(o => o.label)], ['All (6)', 'Done (3)', 'Waiting (1)', 'Failed (0)', 'Rejected (1)', 'Not confirmed (1)', 'Needs your attention (1)'])
})

test('pages: thirty rows, then Show more asks the next page and appends it', async () => {
  const many = Array.from({ length: 45 }, (_, i) => row(i + 1, `Task ${i + 1}`, 'done'))
  const pages = (_, offset) => ({ rows: many.slice(offset, offset + 30), count: 45, counts: { done: 45, waiting: 0, failed: 0, not_confirmed: 0 },
    next_offset: offset + 30 < 45 ? offset + 30 : null, cut: false })
  const calls = []
  const workspace = { workspace: { id: 'ws1', name: 'Bakery', role: 'owner' }, backend: backendOf(pages, calls) }
  const x = load(workspace)
  let ui
  await act(async () => { ui = mount(x, workspace, {}) })
  await flush()
  assert.equal(shown(ui).length, 30)
  const more = () => ui.root.findAll(n => n.type === 'button' && n.props['data-testid'] === 'action-more')
  assert.equal(more().length, 1)
  await act(async () => { more()[0].props.onClick() })
  await flush()
  assert.match(calls.at(-1), /offset=30/)
  assert.equal(shown(ui).length, 45)
  assert.equal(more().length, 0)
})

test('empty: nothing yet is said plainly', async () => {
  const empty = () => ({ rows: [], count: 0, counts: { done: 0, waiting: 0, failed: 0, not_confirmed: 0 }, next_offset: null })
  const workspace = { workspace: { id: 'ws1', name: 'Bakery', role: 'owner' }, backend: backendOf(empty, []) }
  const x = load(workspace)
  let ui
  await act(async () => { ui = mount(x, workspace, {}) })
  await flush()
  assert.equal(words(ui.root.find(n => n.props['data-testid'] === 'action-empty')).trim(), en['ws.actions.empty'])
})

test('home lines: waiting counts the individual cards even when the log groups them', async () => {
  const lines = async (got) => {
    const calls = []
    const workspace = { workspace: { id: 'ws1', name: 'Bakery', role: 'owner' }, backend: backendOf(() => ({ ...got, needs_you: 0 }), calls) }
    const client = { waiting: async () => ({ count: got.needs_you, rows: got.rows }) }
    const x = load(workspace)
    const opened = []
    let ui
    await act(async () => { ui = create(React.createElement(x.LiveProvider, { reader: null },
      React.createElement(x.WorkRecordProvider, { client }, React.createElement(x.ActionLines, { onOpen: o => opened.push(o) })))) })
    await flush()
    assert.deepEqual(calls, ['/background/actions?limit=0&offset=0'])
    return { ui, opened }
  }
  const none = await lines({ rows: [], counts: COUNTS, needs_you: 0, finished_since: 0, failed_since: 0 })
  assert.equal(none.ui.toJSON(), null, 'the home screen stays as it is')
  const some = await lines({ rows: [], counts: COUNTS, needs_you: 1, finished_since: 2, failed_since: 0 })
  const buttonsOf = some.ui.root.findAll(n => n.type === 'button')
  assert.deepEqual(buttonsOf.map(b => words(b).trim()), ['1 request needs your attention', '2 pieces of work finished since you looked'])
  for (const b of buttonsOf) await act(async () => { b.props.onClick() })
  assert.deepEqual(some.opened, ['attention', 'done'])
})

test('refused work and mixed actions only attribute the successful receipt', async () => {
  const rows = [row(1, 'Check', 'done', { kind: 'work' }), row(2, 'A', 'failed', { state: 'rejected' }),
    row(3, 'B', 'done'), row(4, 'C', 'failed', { state: 'expired' }), row(5, 'D', 'failed', { state: 'stopped' })]
  const workspace = { workspace: { id: 'ws1' }, backend: backendOf(() => ({ rows, counts: COUNTS }), []) }
  const x = load(workspace)
  let ui
  await act(async () => { ui = mount(x, workspace) })
  await flush()
  await openAll(ui)
  assert.deepEqual(shown(ui).map(n => words(n).includes(en['ws.actions.by.request'])), [false, false, true, false, false])
  assert.ok(words(rowOf(ui, 'receipt:r2')).includes(en['ws.actions.by.declined']))
})

test('approval in either tab hides old numbers and both home lines recount within two seconds', async () => {
  const { createLiveReader } = await import('../../live/liveChannel.js')
  const { fakeBackend, fakeClock, fakeBrowser, flush: drain } = await import('../../live/liveFakes.mjs')
  const clock = fakeClock(), browser = fakeBrowser()
  let count = 2
  const tabs = []
  try {
    for (let i = 0; i < 2; i++) {
      const backend = fakeBackend()
      let changed
      backend.on = fn => { changed = fn; return () => {} }
      const reader = createLiveReader({ backend, person: 'one', business: 'ws1', env: {
        Channel: browser.Channel, navigator: { locks: browser.locks }, setTimeout: clock.setTimeout,
        clearTimeout: clock.clearTimeout, now: clock.now } })
      const x = load({ workspace: { id: 'ws1' }, backend: backendOf(() => ({ needs_you: 0, rows: [] }), []) })
      const client = { waiting: async () => ({ count, rows: Array.from({ length: count }, (_, id) => ({ id })) }) }
      let ui
      await act(async () => { ui = create(React.createElement(x.LiveProvider, { reader },
        React.createElement(x.WorkRecordProvider, { client }, React.createElement(x.ActionLines), React.createElement(x.WorkLauncher)))) })
      const read = () => {
        const buttons = ui.root.findAllByType('button')
        const badge = buttons.find(b => b.props['data-testid'] === 'work-launcher').props['data-count']
        const line = buttons.find(b => b.props['data-testid'] === 'action-line-needs_you')?.props['data-count']
        return [badge, line]
      }
      tabs.push({ reader, ui, decide: () => changed('action-decision'), read })
    }
    await drain()
    for (const tab of tabs.reverse()) {
      for (const t of tabs) assert.deepEqual(t.read(), [String(count), count])
      count--
      await act(async () => { tab.decide(); await drain() })
      for (const t of tabs) assert.deepEqual(t.read(), [undefined, undefined])
      await act(async () => { await clock.advance(1900); await drain() })
      for (const t of tabs) assert.deepEqual(t.read(), [String(count), count || undefined])
    }
  } finally { for (const t of tabs) { t.reader.stop(); await act(async () => t.ui.unmount()) } }
})

test('every log state and reader has a sentence without attributing a private or unfinished action', async () => {
  const { actionText } = await import('../../hud/chat2/actionText.js')
  for (const role of ['owner', 'admin', 'member']) {
    for (const mine of [true, false]) for (const readable of [true, false]) {
      for (const key of Object.keys(en).filter(k => /^ws[.]actions[.]state[.][a-z_]+$/.test(k))) {
        const code = key.split('.').pop()
        const line = actionText(code, role, { readable, mine, kind: 'record', group: 'done', outcome: 'done', allowed_by: 'request' })
        const words = en['ws.actions.state.' + line.state]
        assert.ok(words, key)
        if (!mine) assert.doesNotMatch(words, /your/i)
        if (!readable) assert.equal(line.by, null)
        if (line.by) {
          assert.ok(en['ws.actions.by.' + line.by], line.by)
          if (code !== 'done') assert.doesNotMatch(en['ws.actions.by.' + line.by], /Done|Allowed|said yes/)
        }
      }
    }
  }
})

test('one grouped row per final state and reader, with the recorded outcome and only usable links', async () => {
  const states = ['done', 'failed', 'expired', 'rejected', 'stopped', 'unknown', 'mixed', 'blocked']
  for (const [role, mine, readable] of [['owner', true, true], ['admin', false, false],
    ['member', true, true], ['member', false, true]]) {
    const rows = states.map((state, i) => row(i, 'Visit', state === 'unknown' ? 'not_confirmed' : state,
      { state, mine, readable, chat: readable ? 'chat' : null, ...(readable ? {} : { message: undefined }) }))
    const counts = Object.fromEntries(rows.map(r => [r.group, 1]))
    const workspace = { workspace: { id: 'ws1', name: 'Shop', role }, backend: backendOf(() => ({ rows, counts }), []) }
    const x = load(workspace)
    let ui
    await act(async () => { ui = mount(x, workspace, { onOpenChat: () => {} }) })
    await flush()
    await openAll(ui)
    assert.equal(shown(ui).length, states.length)
    assert.equal(ui.root.find(n => n.props['data-testid'] === 'action-rows').props['data-count'], states.length)
    for (const [i, n] of shown(ui).entries()) {
      assert.ok(words(n).includes(en['ws.actions.state.' + states[i]]))
      assert.equal(n.findAllByType('a').length, Number(readable))
      if (states[i] === 'rejected') {
        assert.equal(words(n).includes(en['ws.actions.by.declined']), mine && readable)
        assert.doesNotMatch(words(n), /Failed|Waiting for a yes/)
      }
    }
    await act(async () => ui.unmount())
  }
})

test('another tab rejects while the log is open and the old decision disappears before refresh', async () => {
  let change, clear, rejected = false
  const live = { subscribe(kinds, read, invalidate) {
    assert.ok(kinds.includes('actions.waiting'))
    change = read
    clear = invalidate
    return () => {}
  } }
  const workspace = { workspace: { id: 'ws1' }, backend: backendOf(() => ({
    rows: [row(1, 'Call Dana', rejected ? 'rejected' : 'waiting', { state: rejected ? 'rejected' : 'pending' })],
    counts: rejected ? { rejected: 1 } : { waiting: 1 },
  }), []) }
  const x = load(workspace)
  let ui
  await act(async () => { ui = create(React.createElement(x.LiveProvider, { reader: live },
    React.createElement(x.ActionLogWindow, { onClose() {} }))) })
  await flush()
  assert.match(words(ui.root), /Waiting for your yes/)
  rejected = true
  await act(async () => clear())
  assert.equal(shown(ui).length, 0)
  await act(async () => change())
  assert.match(words(ui.root), /Rejected/)
  assert.doesNotMatch(words(ui.root), /Waiting for your yes/)
  await act(async () => ui.unmount())
})

test('a fact opens its source without repeating it in the link', async () => {
  const value = 'my dogs name is Pip'
  const fact = row(1, value, 'done', { id: 'event:e1', kind: 'kept', fact: { id: 'f1', state: 'saved', value },
    message: { chat: 'chat-1', request: 'q1', words: value } })
  const workspace = { workspace: { id: 'ws1', name: 'Bakery', role: 'owner' },
    backend: backendOf(() => ({ rows: [fact], counts: { done: 1 } }), []) }
  let ui
  await act(async () => { ui = mount(load(workspace), workspace) })
  await flush()
  await openAll(ui)
  const line = rowOf(ui, 'event:e1')
  assert.equal(words(line).split(value).length, 2)
  assert.equal(line.findByType('a').props.href, '/chat?open=chat-1&request=q1')
  await act(async () => ui.unmount())
})

test('nine saved facts are one line; it opens to each, and Undo shows what the record holds after it', async () => {
  const fact = (n, state = 'saved', can = ['undo', 'change']) => row(n, `Thing ${n}: value ${n}`, 'done', { id: `event:e${n}`, kind: 'kept',
    allowed_by: undefined, fact: { id: `f${n}`, state }, can })
  const now = new Map(Array.from({ length: 9 }, (_, i) => [`k${i + 1}`, fact(i + 1)]))
  const calls = []
  const backend = {
    async request(url) {
      const q = new URL(url, 'http://x').searchParams
      const rows = q.has('rows') ? q.get('rows').split(',').map(k => now.get(k)).filter(Boolean)
        : [{ fold: 'kept', day: '2026-12-13', count: 9, at, state: 'done', group: 'done', outcome: 'done', readable: true, needs_you: false, keys: [...now.keys()] }]
      return { ok: true, status: 200, json: async () => ({ rows, counts: { done: 9 } }) }
    },
    async json(url) {
      calls.push(url)
      now.set('k2', fact(2, 'undone', []))
      return { undone: true }
    },
  }
  const workspace = { workspace: { id: 'ws1', name: 'Bakery', role: 'owner' }, backend }
  const x = load(workspace)
  let ui
  await act(async () => { ui = mount(x, workspace, { onOpenChat() {} }) })
  await flush()
  assert.equal(shown(ui).length, 0)
  const line = ui.root.find(n => n.props['data-kit'] === 'MenuFold' && n.props['data-fold'] === 'kept')
  assert.match(words(line), /9 facts saved/)
  await openAll(ui)
  assert.equal(shown(ui).length, 9)
  const second = () => rowOf(ui, 'event:e2')
  await press(second().findAllByType('button')[0])
  assert.deepEqual(buttons(second()).map(words), ['Undo', 'Change'])
  await press(buttons(second())[0])
  assert.deepEqual(calls, ['/brain/v2/chats/chat-2/requests/q2/facts/f2/undo'])
  assert.match(words(second()), /Taken back/)
  assert.equal(buttons(second()).length, 0, 'nothing is left to press')
  await act(async () => ui.unmount())
})
