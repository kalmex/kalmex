// Background work lists the work the new chat started: the window drawn for real with
// react-test-renderer, its rows from the one record of work (hud/work/workRecord.js over a fake client of the
// registry's read, GET /background/jobs: rows as backend/services/registry/reads.py work_items `screen` gives them).
// Kit parts and the business are stand-ins; nothing reaches a network.
//
//   rows    every recorded item is a row with its title, the word of its recorded state (workState.js stateOfItem) and
//           its chat link; a blind item only its state
//   stop    Stop only where the record allows it (`can_stop` and an open state not asked to stop); two clicks are one
//           stop request; the row's word then comes from the record read again, never from the click
//   one     the window's rows come from the one read of work only: the old jobs (`data-job`, an old store or route)
//           are no part of it (the plant: the window drawing the old jobs again turns these red)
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
import { stateOfItem } from '../../hud/chat2/workState.js'

const require = createRequire(import.meta.url)
const root = fileURLToPath(new URL('../../..', import.meta.url))
const en = JSON.parse(readFileSync(new URL('../i18n/locales/en.json', import.meta.url), 'utf8'))
const KIT = ['DocumentLink', 'Data', 'Field', 'Button', 'Chip', 'Cluster', 'Hint', 'Note', 'SectionHead', 'Stack', 'Table', 'TableRow', 'IconButton', 'List', 'Text',
  'Menu', 'MenuFold', 'Window', 'FormRow', 'Choice', 'DoneLight']

const bundle = await build({
  stdin: { resolveDir: root, loader: 'js', contents: "export { LiveProvider } from './src/live/useLive.js'; export { WorkRecordProvider } from './src/hud/work/workRecord.js'; export { BackgroundWindow } from './src/shell/workspace/BackgroundWindow.jsx'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'],
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /^react-i18next$|^@kalmex\/ui\/react$|lib\/kit\.js$|WorkspaceProvider\.jsx$|ui\/pieces\.jsx$/ },
      a => ({ path: a.path.split('/').pop(), namespace: 'fake' }))
    b.onResolve({ filter: /OpenRows\.jsx$|WorkspaceProvider\.jsx$/ }, a => a.path.endsWith('OpenRows.jsx') ? { path: 'OpenRows.jsx', namespace: 'part' } : undefined)
    b.onLoad({ filter: /.*/, namespace: 'part' }, a => ({ loader: 'js', contents: 'export const ResultView = () => null; export const useWorkspace = () => ({})' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, a => ({ loader: 'js', contents: a.path === 'react-i18next'
      ? `const en = ${JSON.stringify(en)};
         const t = (k, o = {}) => {
           const v = en[k] ?? (o.count !== undefined ? en[k + (o.count === 1 ? '_one' : '_other')] : undefined) ?? k
           return String(v).replace(/{{(\\w+)}}/g, (_, n) => (o[n] ?? '')) }
         const kept = { t }
         export function useTranslation() { return kept }`
      : a.path === 'WorkspaceProvider.jsx' ? 'export const useWorkspace = () => globalThis.__workspace'
        : a.path === 'pieces.jsx' ? 'export const Refusal = () => null'
          : `import { createElement } from 'react'
           const part = (tag, name) => ({ children, variant, compact, label, title, note, state, cols, head, stack, short, onBack, onClose, options, roll, ...rest }) =>
             createElement(tag, { ...rest, 'data-kit': name, 'data-label': label, 'data-title': typeof title === 'string' ? title : undefined, 'data-state': state },
               name === 'MenuFold' ? title : title && name === 'SectionHead' ? createElement('h3', null, title) : null, note ? createElement('i', null, note) : null, rest.action, children)
           ${newParts}
           ${KIT.filter(n => !NEW_PARTS.includes(n)).map(n => `export const ${n} = part(${n === 'Button' || n === 'IconButton' ? "'button'" : "'div'"}, '${n}')`).join('\n')}` }))
  } }],
})

function load(workspace) {
  const context = vm.createContext({ module: { exports: {} }, require, console, Date, JSON, Promise, Math, Intl, setTimeout,
    clearTimeout, URL, URLSearchParams, WeakSet, Object, __workspace: workspace })
  context.globalThis = context
  context.exports = context.module.exports
  vm.runInContext(bundle.outputFiles[0].text, context)
  return context.module.exports
}
const words = node => (node.children || []).map(c => (typeof c === 'string' ? c : words(c))).join(' ')
const flush = () => act(async () => { for (let i = 0; i < 10; i++) await Promise.resolve() })

// The other parts of the window (quiet hours, held messages, schedules) answer with nothing to list.
const ops = { async request() { return { ok: true, status: 200, json: async () => ({ schedules: [], messages: [],
  quiet_enabled: false, quiet_start: '22:00', quiet_end: '07:00' }) } } }
const WORKSPACE = { workspace: { id: 'ws1', name: 'Bakery', role: 'owner' }, backend: ops }

// Work the new chat started, as the screen read records it (the person asking is its author unless said otherwise)
const at = '2026-11-28T09:00:00Z'
const row = (wid, title, state, more = {}) => ({ work_item_id: wid, job: `card-${wid}`, chat: `chat-${wid}`, readable: true, number: Number(wid.slice(1)),
  title, state, stopping: false, kind: 'quick', created: at, can_stop: !['done', 'stopped', 'failed'].includes(state), ...more })
const RECORDED = [
  row('w1', 'Find bakery suppliers near Haifa', 'running'),                                  // a background request
  row('w2', 'Compare flour prices', 'running', { kind: 'long', steps_total: 3, steps_done: 1, step_now: 2 }),  // ask first, approved
  row('w3', 'Draft the spring newsletter', 'queued', { kind: 'long' }),                     // a long work, starting
  row('w4', 'Read the supplier mails', 'running', { stopping: true, can_stop: false }),     // asked to stop
  row('w5', 'Summarise the week', 'done', { cost_usd: 0.0123 }),
  row('w6', 'Check the tile order', 'failed', { failure_code: 'usage_unavailable' }),
  row('w7', 'Write a long story', 'stopped'),
  row('w8', 'A member\'s shared study', 'running', { can_stop: false }),                    // someone else's: no Stop here
  { readable: false, state: 'running', kind: 'think', created: at },                         // blind: its state only
]

function workClient(pages) {
  const calls = []
  let n = 0
  return { calls,
    items: async () => { calls.push(['items']); return pages[Math.min(n++, pages.length - 1)] },
    decide: async () => ({}),
    stop: async (wid) => { calls.push(['stop', wid]); return { id: wid, state: 'running', stopping: true } } }
}

function mount(x, client, props = {}) {
  const { LiveProvider, WorkRecordProvider, BackgroundWindow } = x
  return create(React.createElement(LiveProvider, { reader: null }, React.createElement(WorkRecordProvider, { client },
    React.createElement(BackgroundWindow, { onClose() {}, onBack() {}, ...props }))))
}

const rowOf = (ui, wid) => ui.root.find(n => n.props['data-kit'] === 'TableRow' && n.props['data-work'] === wid)
const buttons = (node, id) => node.findAll(n => n.type === 'button' && n.props['data-testid'] === id)

test('rows: every work the new chat started is a row of Background work with its title, its recorded state and its chat', async () => {
  const x = load(WORKSPACE)
  const client = workClient([{ items: RECORDED, running: 6, cut: false, scope: 'business' }])
  const opened = []
  let ui
  await act(async () => { ui = mount(x, client, { onOpenChat: (cid) => opened.push(cid) }) })
  await flush()
  const work = ui.root.findAll(n => n.props['data-kit'] === 'TableRow' && n.props['data-work'] !== undefined)
  assert.equal(work.length, RECORDED.length, 'one row per recorded item')
  for (const item of RECORDED.filter(r => r.readable)) {
    const r = rowOf(ui, item.work_item_id)
    // the list names each work by its title; the inner number is not drawn (5f7622896)
    assert.match(words(r), new RegExp(item.title.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
    assert.doesNotMatch(words(r), new RegExp(`(^|\\s)${item.number}\\. `))
    const life = stateOfItem(item)
    assert.equal(words(r.find(n => n.props['data-kit'] && n.props['data-testid'] === 'work-state')).trim(), en[life.word], `${item.work_item_id}: the recorded state`)
    const link = buttons(r, 'work-open-chat')
    assert.equal(link.length, 1, `${item.work_item_id}: its chat link`)
    await act(async () => { link[0].props.onClick() })
  }
  assert.deepEqual(opened, RECORDED.filter(r => r.readable).map(r => r.chat), 'each link opens the chat of its own work')
  assert.match(words(rowOf(ui, 'w4')), /Stopping/)
  assert.match(words(rowOf(ui, 'w6')), new RegExp(en['work.failure.usage_unavailable'].slice(0, 20).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
  const blind = rowOf(ui, '')
  assert.equal(words(blind.find(n => n.props['data-kit'] && n.props['data-testid'] === 'work-state')).trim(), en['hud.work.state.running'])
  assert.equal(blind.findAllByType('button').length, 0, 'blind work: its state only, no link and no Stop')
  assert.equal(ui.root.findAll(n => n.props['data-job'] !== undefined).length, 0, 'no row of the old jobs')
  assert.deepEqual(client.calls, [['items']], 'the rows are the one read of work, read once')
})

test('stop: Stop shows only where the record allows it; two clicks are one stop; the word then comes from the record', async () => {
  const x = load(WORKSPACE)
  const after = RECORDED.map(r => (r.work_item_id === 'w1' ? { ...r, stopping: true, can_stop: false } : r))
  const client = workClient([{ items: RECORDED, running: 6 }, { items: after, running: 6 }])
  let ui
  await act(async () => { ui = mount(x, client, { onOpenChat() {} }) })
  await flush()
  const withStop = RECORDED.filter(r => r.readable && buttons(rowOf(ui, r.work_item_id), 'work-stop').length).map(r => r.work_item_id)
  const allowed = RECORDED.filter(r => r.readable && r.can_stop && stateOfItem(r).stoppable).map(r => r.work_item_id)
  assert.deepEqual(withStop, allowed)
  assert.deepEqual(withStop, ['w1', 'w2', 'w3'], 'open work of the author not yet asked to stop; never finished, stopping or others\' work')
  const stop = buttons(rowOf(ui, 'w1'), 'work-stop')[0]
  assert.equal(words(stop).trim(), en['hud.work.stop'])
  await act(async () => { stop.props.onClick(); stop.props.onClick() })
  await flush()
  assert.deepEqual(client.calls.filter(c => c[0] === 'stop'), [['stop', 'w1']], 'one stop request')
  assert.equal(client.calls.filter(c => c[0] === 'items').length, 2, 'the window reads the record again after the stop')
  const w1 = rowOf(ui, 'w1')
  assert.equal(words(w1.find(n => n.props['data-kit'] && n.props['data-testid'] === 'work-state')).trim(), en['hud.work.state.stopping'])
  assert.equal(buttons(w1, 'work-stop').length, 0, 'asked to stop: no second Stop')
})

test('stop: a refused stop says so and the row keeps the state the record reads', async () => {
  const x = load(WORKSPACE)
  const client = workClient([{ items: [RECORDED[0]], running: 1 }])
  client.stop = async (wid) => { client.calls.push(['stop', wid]); throw Object.assign(new Error('refused'), { status: 409, code: 'state' }) }
  let ui
  await act(async () => { ui = mount(x, client) })
  await flush()
  await act(async () => { buttons(rowOf(ui, 'w1'), 'work-stop')[0].props.onClick() })
  await flush()
  assert.equal(words(rowOf(ui, 'w1').find(n => n.props['data-kit'] && n.props['data-testid'] === 'work-state')).trim(), en['hud.work.state.running'])
  assert.equal(buttons(rowOf(ui, 'w1'), 'work-stop').length, 1, 'Stop again is possible after a refusal')
})

test('one: the window draws the one read of work; the shell gives Background work the chat link where it has a chat', () => {
  const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8')
  const win = src('./BackgroundWindow.jsx')
  assert.match(win, /<WorkItems fold onOpenChat=\{onOpenChat\} \/>/)
  assert.doesNotMatch(win, /data-job|kalmex_jobs|\/background\/jobs|client\.jobs|createWorkClient/)
  assert.doesNotMatch(src('./operationsClient.js'), /\bjobs\s*:/, 'the window\'s own client has no list of work')
  const windows = src('./WorkspaceWindows.jsx')
  assert.match(windows, /<BackgroundWindow \{\.\.\.bar\} onOpenChat=\{onOpenChat\} \/>/)
  for (const screen of ['../../hud/HudScreen.jsx', './PhoneChat.jsx']) {
    assert.match(src(screen), /const openChat = \(cid, rid\) => \{ rt\.actions\.openChat\(cid, rid\); leaveTo\('\/chat'\) \}/, screen)
    assert.match(src(screen), /onSignOut=\{\(\) => auth\.signOut\(\)\} onOpenChat=\{openChat\}/, screen)
  }
})
