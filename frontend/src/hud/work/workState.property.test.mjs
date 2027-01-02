// A runtime property test: every screen
// part that draws a job's state draws exactly what the one table (chat2/workState.js stateOfItem) and the one record
// say, for every state value of a job (jobStateFakes.mjs) and for random
// sequences of them. The text guard of the maintainers is the first line; this test judges what the parts
// DO, so a helper that decides a state on its own, under any name or spelling, turns it red.
//   the corner count    WorkLauncher draws waiting decisions independently of running work
//   the Work window     WorkItems: each row's chip is the table's word, open rows under Running, the rest under
//                       Finished, the header's count the read's
//   Background work     the same list inside BackgroundWindow
//   the chat            hud/chat2/stateWords.property.test.mjs (rendered rows against the same table)
import { NEW_PARTS, newParts } from '../chat2/kitFakes.mjs'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'
import { stateOfItem } from '../chat2/workState.js'
import { GROUPS } from './jobStateFakes.mjs'

const require = createRequire(import.meta.url)
const root = fileURLToPath(new URL('../../..', import.meta.url))
const en = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
// every state value of the one schema; the open ones are what the database counts as running
const STATES = [...new Set(Object.values(GROUPS).flat())].sort()
const OPEN = new Set(GROUPS.open)
const KIT = ['DocumentLink', 'Data', 'Field', 'Button', 'Chip', 'Cluster', 'Hint', 'Note', 'SectionHead', 'Menu', 'MenuFold', 'Stack', 'Table', 'TableRow', 'IconButton', 'List', 'Text',
  'Window', 'FormRow', 'Choice', 'DoneLight']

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

test('the schema gives the states and the table knows every one of them', () => {
  assert.ok(STATES.length >= 5, STATES.join())
  for (const s of STATES) assert.ok(stateOfItem({ state: s }).word, s)
})

// ------------------------------------------------------------------ the corner count, the Work window, Background work

const bundle = await build({
  stdin: { resolveDir: root, loader: 'js', contents: "export { WorkItems } from './src/hud/work/WorkItems.jsx'; export { WorkLauncher } from './src/hud/work/WorkLauncher.jsx'; export { LiveProvider } from './src/live/useLive.js'; export { WorkRecordProvider } from './src/hud/work/workRecord.js'; export { BackgroundWindow } from './src/shell/workspace/BackgroundWindow.jsx'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'],
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /^react-i18next$|^@kalmex\/ui\/react$|lib\/kit\.js$|WorkspaceProvider\.jsx$|ui\/pieces\.jsx$/ },
      a => ({ path: a.path.split('/').pop(), namespace: 'fake' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, a => ({ loader: 'js', contents: a.path === 'react-i18next'
      ? `const en = ${JSON.stringify(en)};
         const t = (k, o = {}) => {
           const v = en[k] ?? (o.count !== undefined ? en[k + (o.count === 1 ? '_one' : '_other')] : undefined) ?? k
           return String(v).replace(/{{(\\w+)}}/g, (_, n) => (o[n] ?? '')) }
         const kept = { t }   // one t for the life of the screen, as react-i18next gives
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

/** A read of work as the database answers it: random items of the schema's states, `running` counted by its rule. */
function read(r, n) {
  const items = Array.from({ length: n }, (_, i) => {
    const state = pick(r, STATES)
    return { work_item_id: `w${i}`, job: `j${i}`, chat: 'c1', request: 'q1', title: `Item ${i + 1}`, state, can_stop: OPEN.has(state), cost_usd: 0, kind: 'long', created: '2026-11-28T09:00:00Z' }
  })
  return { items, running: items.filter(x => OPEN.has(x.state)).length + Math.floor(r() * 3), cut: false, scope: 'person' }
}

/** Every row of every list drawn: its chip is the table's word, and it stands under Running only when open. */
function listAgrees(ui, body, where) {
  const lists = ui.root.findAll(n => n.props['data-testid'] === 'work-items')
  assert.ok(lists.length >= 1, where)
  for (const list of lists) {
    assert.equal(list.props['data-running'], body.running, `${where}: the header counts the read's running`)
    const tables = list.findAll(n => n.props['data-kit'] === 'Table')
    const sections = tables.map(tbl => ({ label: tbl.props['data-label'],
      rows: tbl.findAll(n => n.props['data-kit'] === 'TableRow').map(row => row.props['data-work']) }))
    for (const item of body.items) {
      const life = stateOfItem(item)
      const row = list.find(n => n.props['data-kit'] === 'TableRow' && n.props['data-work'] === item.work_item_id)
      const chip = words(row.find(n => n.props['data-kit'] && n.props['data-testid'] === 'work-state')).trim()
      assert.equal(chip, life.word ? en[life.word] : '', `${where}: ${item.state}`)
      const under = sections.find(s => s.rows.includes(item.work_item_id))?.label
      assert.equal(under, en[life.open ? 'hud.work.running' : 'hud.work.finished'], `${where}: ${item.state} is listed as the table says`)
    }
  }
}

function fakeClient(pages) {
  let n = 0
  return { items: async () => pages[Math.min(n++, pages.length - 1)], decide: async () => ({}) }
}

test('the corner count and the Work window: every state of the schema, then 40 random reads, as the one record says', async () => {
  const x = load({})
  const reads = STATES.map(s => ({ items: [{ work_item_id: 'w0', job: 'j0', chat: 'c1', request: 'q1', title: 'Item 1', state: s, can_stop: OPEN.has(s), cost_usd: 0,
    kind: 'long', created: '2026-11-28T09:00:00Z' }], running: OPEN.has(s) ? 1 : 0, cut: false, scope: 'person' }))
  const r = random(7)
  for (let i = 0; i < 40; i += 1) reads.push(read(r, 1 + Math.floor(r() * 6)))
  for (const [i, body] of reads.entries()) {
    let ui
    const count = i % 7
    const client = { ...fakeClient([body]), waiting: async () => ({ rows: Array.from({ length: count }, (_, id) => ({ id })), count }) }
    await act(async () => {
      ui = create(React.createElement(x.LiveProvider, { reader: null }, React.createElement(x.WorkRecordProvider,
        { client }, React.createElement(x.WorkItems), React.createElement(x.WorkLauncher, { open: false, onOpen() {} }))))
    })
    await flush()
    const corner = ui.root.find(n => n.props['data-testid'] === 'work-launcher')
    assert.equal(corner.props['data-count'], String(count), `read ${i}: the corner draws waiting requests`)
    listAgrees(ui, body, `read ${i}`)
    await act(async () => { ui.unmount() })
  }
})

test('Background work: the same list, as the one record says, for random reads', async () => {
  const backend = { async request() { return { ok: true, status: 200, json: async () => ({ schedules: [], messages: [],
    quiet_enabled: false, quiet_start: '22:00', quiet_end: '07:00' }) } } }
  const x = load({ workspace: { id: 'ws1', name: 'Bakery', role: 'owner' }, backend })
  const r = random(11)
  for (let i = 0; i < 20; i += 1) {
    const body = read(r, 1 + Math.floor(r() * 6))
    let ui
    await act(async () => {
      ui = create(React.createElement(x.LiveProvider, { reader: null }, React.createElement(x.WorkRecordProvider,
        { client: fakeClient([body]) }, React.createElement(x.BackgroundWindow, { onClose() {}, onBack() {} }))))
    })
    await flush()
    assert.equal(ui.root.findAll(n => n.props['data-testid'] === 'background-window').length, 1)
    listAgrees(ui, body, `background ${i}`)
    await act(async () => { ui.unmount() })
  }
})
