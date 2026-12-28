// The runtime property of S18 - WORK-HANDOFF-S4-FIX2 (CHECK-S4-FIX M1; engineering rules 16, 17 and 31): every screen
// part that draws a work's state draws exactly what the one table (chat2/workState.js stateOfItem) and the one record
// say, for every state value of the one schema (the registry's stores.json, work.items `states`) and for random
// sequences of them. The text guard (tools/guards/state_words.py) is the first line; this test judges what the parts
// DO, so a helper that decides a state on its own, under any name or spelling, turns it red.
//
//   the orb             signalFromChat over the chat's stream: `reading` is a busy work, `approvalsOpen` counts the
//                       waiting ones, `readingStep` is the busy work's running step
//   the corner count    WorkLauncher draws waiting decisions independently of running work
//   the Work window     WorkItems: each row's chip is the table's word, open rows under Running, the rest under
//                       Finished, the header's count the read's
//   Background work     the same list inside BackgroundWindow
//   the chat's line     hud/chat2/stateWords.property.test.mjs (rendered rows against stateOf, the same table)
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
import { initialState, reduce } from '../chat2/requestState.js'
import { ev, received, TEST_PERSON } from '../chat2/eventFakes.mjs'
import { signalFromChat } from '../orb/chatSignal.js'
import { observeReplay } from '../orb/replaySignal.js'

const require = createRequire(import.meta.url)
const root = fileURLToPath(new URL('../../..', import.meta.url))
const en = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
const stores = JSON.parse(readFileSync(new URL('../../../../backend/services/registry/stores.json', import.meta.url), 'utf8'))
const GROUPS = stores.items['work.items'].states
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
  assert.ok(STATES.length >= 9, STATES.join())
  for (const s of STATES) assert.ok(stateOfItem({ state: s }).word, s)
})

// ------------------------------------------------------------------ the orb

/** A chat whose requests each hand over to a work item; then every frame moves one of them to a state of the schema. */
function chatFrames(r, n, moves) {
  const frames = []
  let seq = 0
  const next = () => (seq += 1)
  for (let i = 1; i <= n; i += 1) {
    frames.push(received(next(), `q${i}`, `Question ${i}`))
    frames.push(ev(next(), 'request.outcome', `q${i}`, { outcome: 'delegate', routing: {} }))
    frames.push(ev(next(), 'ack.committed', `q${i}`, { text: `Kalmex will look at item ${i}.` }))
    frames.push(ev(next(), 'work.created', `q${i}`, { work_item_id: `w${i}`, kind: 'long', title: `Item ${i}`, executor: 'inline' }))
    frames.push(ev(next(), 'request.state', `q${i}`, { state: 'working' }))
    frames.push(ev(next(), 'work.planned', `q${i}`, { work_item_id: `w${i}`, steps: [{ n: 1, title: `Step one of ${i}`, state: 'running' },
      { n: 2, title: `Step two of ${i}`, state: 'pending' }] }))
  }
  for (let m = 0; m < moves; m += 1) {
    const i = 1 + Math.floor(r() * n)
    frames.push(ev(next(), 'work.state', `q${i}`, { work_item_id: `w${i}`, state: pick(r, STATES), stopping: r() < 0.3,
      executor: 'inline' }))
  }
  return frames
}

function orbAgrees(state, where) {
  const signal = signalFromChat(state, { me: TEST_PERSON })
  const works = Object.values(state.work)
  // Historical plans cannot start activity or ask for approval on this release.
  const want = { reading: false, approvalsOpen: 0, readingStep: '' }
  const got = { reading: signal.reading, approvalsOpen: signal.approvalsOpen, readingStep: signal.readingStep }
  assert.deepEqual(got, want, `${where}: the orb against the table (works ${JSON.stringify(works.map(w => [w.state, !!w.stopping]))})`)
  assert.equal(signalFromChat(state, { me: 'someone-else' }).approvalsOpen, 0, `${where}: another person's wait lit needs you`)
}

test('the orb stays idle for every historical plan state', () => {
  for (const s of STATES) {
    for (const stopping of [false, true]) {
      const observe = observeReplay()
      let state = initialState()
      observe(state, { type: 'ready', after: 0 }, 1000)
      const frames = chatFrames(random(1), 1, 0)
      frames.push(ev(frames.length + 1, 'work.state', 'q1', { work_item_id: 'w1', state: s, stopping, executor: 'inline' }))
      for (const f of frames) { state = reduce(state, f).state; observe(state, f, 1000) }
      assert.equal(state.ignored, 0)
      orbAgrees(state, `${s} stopping=${stopping}`)
    }
  }
})

test('the orb: random sequences of states over several works (60 seeded runs), after every frame', () => {
  for (let seed = 1; seed <= 60; seed += 1) {
    const r = random(seed)
    const observe = observeReplay()
    let state = initialState()
    observe(state, { type: 'ready', after: 0 }, 1000)
    const n = 1 + Math.floor(r() * 3)
    for (const f of chatFrames(r, n, 12)) {
      state = reduce(state, f).state
      observe(state, f, 1000)
      // once every request has handed over to its work (6 frames each), the orb reads only what the works say
      if (f.seq > 6 * n) orbAgrees(state, `seed ${seed} after seq ${f.seq}`)
    }
  }
})

// ------------------------------------------------------------------ the corner count, the Work window, Background work

const bundle = await build({
  stdin: { resolveDir: root, loader: 'js', contents: "export { WorkItems } from './src/hud/work/WorkItems.jsx'; export { WorkLauncher } from './src/hud/work/WorkLauncher.jsx'; export { LiveProvider } from './src/live/useLive.js'; export { WorkRecordProvider } from './src/hud/work/workRecord.js'; export { BackgroundWindow } from './src/shell/workspace/BackgroundWindow.jsx'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'],
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /^react-i18next$|^@kalmex\/ui\/react$|lib\/kit\.js$|WorkspaceProvider\.jsx$|ui\/pieces\.jsx$/ },
      a => ({ path: a.path.split('/').pop(), namespace: 'fake' }))
    b.onResolve({ filter: /OpenRows\.jsx$/ }, () => ({ path: 'part', namespace: 'part' }))
    b.onLoad({ filter: /.*/, namespace: 'part' }, () => ({ loader: 'js', contents: 'export const ResultView = () => null; export const useWorkspace = () => ({})' }))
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
    return { work_item_id: `w${i}`, chat: 'c1', readable: true, number: i + 1, title: `Item ${i + 1}`, state,
      stopping: r() < 0.3, kind: 'long', created: '2026-11-28T09:00:00Z' }
  })
  return { items, running: items.filter(x => OPEN.has(x.state)).length + Math.floor(r() * 3), cut: false, scope: 'business' }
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
      assert.equal(chip, life.word ? en[life.word] : '', `${where}: ${item.state} stopping=${item.stopping}`)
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
  const reads = STATES.flatMap(s => [false, true].map(stopping => ({ items: [{ work_item_id: 'w0', chat: 'c1', readable: true,
    number: 1, title: 'Item 1', state: s, stopping, kind: 'long', created: '2026-11-28T09:00:00Z' }],
  running: OPEN.has(s) ? 1 : 0, cut: false, scope: 'business' })))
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
