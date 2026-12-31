// The work of the business on the screen: the one list of work
// (WorkItems: the Work window and Background work) and the work count in the corner (WorkLauncher), rendered for real
// with react-test-renderer over the one read of work on the screen (workRecord.js) on a fake client of the registry's
// reads (GET /background/jobs and /background/open-items) and a fake live reader. Kit parts and words are stand-ins (the English words of the
// translation file); nothing here reaches a network.
//
//   case 1  the corner's count is the waiting list's count, read again on a note of work (never a number the screen
//           writes); the list shows open and finished work, its step and its cost from the read
//   case 6  no screen writes a count of its own (`count: 0` gone)
//   one read  the Work window and Background work share one jobs read, waiting counters share one waiting read;
//           every row's state is workState.js stateOfItem of its own item, the word the chat's work line shows for the
//           same record; the open states are the registry's `open` group
import { NEW_PARTS, newParts } from '../chat2/kitFakes.mjs'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'
import { createWorkClient } from './workClient.js'
import { createWorkRecord, shownOf } from './workRecord.js'
import { stateOf, stateOfItem } from '../chat2/workState.js'

const require = createRequire(import.meta.url)
const root = fileURLToPath(new URL('../../..', import.meta.url))
const en = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
Object.assign(en, JSON.parse(readFileSync(new URL('../chat2/locales/en.json', import.meta.url), 'utf8')))
const stores = JSON.parse(readFileSync(new URL('../../../../backend/services/registry/stores.json', import.meta.url), 'utf8'))
const KIT = ['DocumentLink', 'Data', 'Choice', 'Field', 'Button', 'Chip', 'Cluster', 'Hint', 'Note', 'SectionHead', 'Menu', 'MenuFold', 'Stack', 'Table', 'TableRow', 'IconButton', 'List', 'Text']
const STATES = ['queued', 'planning', 'running', 'waiting_approval', 'waiting_info', 'paused', 'done', 'stopped', 'failed']

const bundle = await build({
  stdin: { resolveDir: root, loader: 'js', contents: "export { WorkItems } from './src/hud/work/WorkItems.jsx'; export { WorkLauncher } from './src/hud/work/WorkLauncher.jsx'; export { LiveProvider } from './src/live/useLive.js'; export { WorkRecordProvider } from './src/hud/work/workRecord.js'; export { useOtherWaiting } from './src/hud/work/waiting.js'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'],
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /^react-i18next$|^@kalmex\/ui\/react$|lib\/kit\.js$/ }, a => ({ path: a.path.split('/').pop(), namespace: 'fake' }))
    b.onResolve({ filter: /OpenRows\.jsx$|WorkspaceProvider\.jsx$/ }, a => a.path.endsWith('OpenRows.jsx') ? { path: 'OpenRows.jsx', namespace: 'part' } : { path: 'host', namespace: 'part' })
    b.onLoad({ filter: /.*/, namespace: 'part' }, a => ({ loader: 'js', contents: 'export const ResultView = () => null; export const useWorkspace = () => ({})' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, a => ({ loader: 'js', contents: a.path === 'react-i18next'
      ? `const en = ${JSON.stringify(en)};
         export function useTranslation() { return { t: (k, o = {}) => {
           const v = en[k] ?? (o.count !== undefined ? en[k + (o.count === 1 ? '_one' : '_other')] : undefined) ?? k
           return String(v).replace(/{{(\\w+)}}/g, (_, n) => (o[n] ?? '')) } } }`
      : `import { createElement } from 'react'
           const part = (tag, name) => ({ children, variant, compact, label, title, note, state, cols, head, stack, ...rest }) =>
             createElement(tag, { ...rest, 'data-kit': name, 'data-label': label, 'data-title': title, 'data-state': state },
               title && name === 'SectionHead' ? createElement('h3', null, title) : null, note ? createElement('i', null, note) : null, children)
           ${newParts}
           ${KIT.filter(n => !NEW_PARTS.includes(n)).map(n => `export const ${n} = part(${n === 'Button' || n === 'IconButton' ? "'button'" : "'div'"}, '${n}')`).join('\n')}` }))
  } }],
})

function load() {
  const context = vm.createContext({ module: { exports: {} }, require, console, Date, JSON, Promise, Math, Intl, setTimeout,
    clearTimeout, URL, WeakSet, Object })
  context.globalThis = context
  context.exports = context.module.exports
  vm.runInContext(bundle.outputFiles[0].text, context)
  return context.module.exports
}

const words = node => (node.children || []).map(c => (typeof c === 'string' ? c : words(c))).join(' ')
const flush = () => act(async () => { for (let i = 0; i < 10; i++) await Promise.resolve() })

function reader() {
  const subs = []
  return { subs, subscribe(kinds, reread, invalidate) { const s = { kinds, reread, invalidate }; subs.push(s); return () => subs.splice(subs.indexOf(s), 1) },
    note(kind) { for (const s of [...subs]) if (s.kinds.includes(kind)) { s.invalidate?.(); s.reread() } } }
}

const RUNNING = { work_item_id: 'w1', chat: 'c1', readable: true, number: 3, title: 'Solar tenders', state: 'running',
  stopping: false, kind: 'long', steps_total: 4, steps_done: 1, step_now: 2, cost_usd: 0.25, open: 1, created: '2026-11-25T08:00:00Z' }
const BLIND = { readable: false, state: 'running', kind: 'think', created: '2026-11-25T07:00:00Z' }
const WAITING = { work_item_id: 'w2', chat: 'c1', readable: true, number: 4, title: 'Market study', state: 'waiting_approval',
  stopping: false, kind: 'long', waiting: 'action', job: 'card2', created: '2026-11-25T09:00:00Z' }
const DONE = { work_item_id: 'w0', chat: 'c1', readable: true, number: 1, title: 'Flour quote', state: 'done', kind: 'quick',
  stopping: false, steps_total: 2, steps_done: 2, cost_usd: 0.004, basis: 'estimated', created: '2026-11-24T09:00:00Z' }

function fakeClient(pages) {
  const calls = []
  let n = 0
  return { calls, items: async () => { calls.push(['items']); return pages[Math.min(n++, pages.length - 1)] } }
}

/** The screen as the shell mounts it: the live reader, the one record of work, and the parts that show it. */
function mount(exports, client, live, ...parts) {
  const { LiveProvider, WorkRecordProvider } = exports
  return create(React.createElement(LiveProvider, { reader: live || null },
    React.createElement(WorkRecordProvider, { client }, ...parts)))
}

test('case 1: the list shows open and finished work from the read, with step and cost; blind work only its state', async () => {
  const x = load()
  const client = fakeClient([{ items: [WAITING, RUNNING,
    { ...BLIND, mail_results: ['Private address'] }, { ...DONE, mail_results: ['Not confirmed. Look in Sent.'] }], running: 3, cut: false, scope: 'business' }])
  const live = reader()
  let ui
  await act(async () => { ui = mount(x, client, live, React.createElement(x.WorkItems)) })
  await flush()
  const text = words(ui.toJSON())
  assert.match(text, /3 running/)
  assert.match(text, /Market study/)
  assert.match(text, /Not confirmed. Look in Sent./)
  assert.doesNotMatch(text, /Private address/)
  assert.match(text, /Solar tenders/)
  assert.match(text, /Step 2 of 4/)
  assert.match(text, /Cost so far \$0\.25 \(some charges are not settled yet\)/)
  assert.match(text, /Work in a chat you cannot open/)
  assert.match(text, /Finished.*Flour quote.*Cost \$0\.004.*Estimated/s)
  const blind = ui.root.findAll(n => n.props['data-state'] === 'running' && n.props['data-work'] === '')
  assert.equal(blind.length, 1)
  assert.doesNotMatch(words(blind[0]), /Cost|Step/)
  assert.match(words(blind[0]), /Working/)
  // the prices, what waits (WaitingProvider), the work, and who may see it: one listener each
  assert.equal(JSON.stringify(live.subs.map(s => s.kinds)), JSON.stringify([['costs.charges'],
    ['actions.done', 'actions.waiting', 'team.members'], ['work.items'], ['team.members']]))
})

test('case 1: the corner count is the read, read again on a note of work; before a read there is no count', async () => {
  const backend = { calls: [], answers: [{ rows: [], count: 0 }, { rows: [{ id: 'a1' }], count: 1 }],
    async request(path) { this.calls.push(path); const body = this.answers[Math.min(this.calls.length - 1, 1)]; return { ok: true, status: 200, json: async () => body } } }
  const x = load()
  const live = reader()
  let ui
  await act(async () => { ui = mount(x, createWorkClient({ backend }), live, React.createElement(x.WorkLauncher, { open: false, onOpen() {} })) })
  await flush()
  const button = () => ui.root.find(n => n.type === 'button' && n.props['data-testid'] === 'work-launcher')
  assert.equal(button().props['data-count'], '0')
  assert.equal(button().props['data-label'], 'Open work, 0 waiting')
  await act(async () => { live.note('actions.waiting') })
  await flush()
  assert.equal(button().props['data-count'], '1')
  assert.equal(button().props['data-label'], 'Open work, 1 waiting')
  assert.equal(button().props['data-title'], 'Work: 1 waiting')
  assert.equal(words(ui.root.findByProps({ className: 'hud-work-count' })), '1')
  assert.deepEqual(backend.calls, ['/background/open-items', '/background/open-items'])
  // A failed read must not claim an outdated count.
  backend.request = async () => ({ ok: false, status: 500, json: async () => ({}) })
  await act(async () => { live.note('actions.done') })
  await flush()
  assert.equal(button().props['data-count'], undefined)
  await act(async () => { ui.unmount() })
})

test('the corner and other chats share a waiting read separate from running work, one GET per note of that list', async () => {
  const backend = { calls: [], n: 0,
    async request(path) {
      this.calls.push(path)
      if (path === '/background/open-items') {
        const rows = this.calls.length <= 2 ? [{ chat_id: 'c1' }, { chat_id: 'c2' }] : [{ chat_id: 'c1' }]
        return { ok: true, json: async () => ({ rows, count: rows.length }) }
      }
      this.n += 1
      const body = this.n === 1 ? { items: [RUNNING], running: 4, cut: true }
        : { items: [{ ...RUNNING, stopping: true }], running: 3, cut: true }
      return { ok: true, status: 200, json: async () => body } } }
  const x = load()
  const live = reader()
  const Other = () => React.createElement('span', { 'data-other': x.useOtherWaiting('c1') })
  let ui
  await act(async () => {
    ui = mount(x, createWorkClient({ backend }), live, React.createElement(x.WorkItems), React.createElement(x.WorkItems),
      React.createElement(x.WorkLauncher, { open: false, onOpen() {} }), React.createElement(Other))
  })
  await flush()
  assert.deepEqual([...backend.calls].sort(), ['/background/jobs', '/background/open-items'])
  const chips = () => ui.root.findAll(n => n.props['data-testid'] === 'work-state' && n.props['data-kit'] === 'Chip').map(words)
  assert.deepEqual(chips(), ['Working', 'Working'])
  const corner = () => ui.root.findAllByType('button').find(n => n.props['data-testid'] === 'work-launcher').props['data-count']
  assert.equal(corner(), '2')
  assert.equal(ui.root.findByType(Other).findByType('span').props['data-other'], 1)
  assert.ok(ui.root.findAll(n => n.props['data-testid'] === 'work-items').every(n => n.props['data-running'] === 4))
  await act(async () => { live.note('work.items') })
  await flush()
  assert.deepEqual(backend.calls.slice(2), ['/background/jobs'])
  assert.deepEqual(chips(), ['Stopping', 'Stopping'], 'the record\'s stop flag, in both windows at once')
  assert.equal(corner(), '2')
  await act(async () => { live.note('actions.waiting') })
  await flush()
  assert.deepEqual(backend.calls.slice(3), ['/background/open-items'])
  assert.equal(corner(), '1')
  assert.equal(ui.root.findByType(Other).findByType('span').props['data-other'], 0)
  // a message, or anything else of a chat, changes neither list
  await act(async () => { for (const kind of ['chats.requests', 'chats.chats']) live.note(kind) })
  await flush()
  assert.equal(backend.calls.length, 4)
})

test('one read: every recorded state is drawn with the word the chat\'s work line shows for the same record', async () => {
  const x = load()
  for (const state of STATES) {
    for (const stopping of [false, true]) {
      const item = { ...RUNNING, work_item_id: `w-${state}`, state, stopping }
      const client = fakeClient([{ items: [item], running: 1 }])
      let ui
      await act(async () => { ui = mount(x, client, null, React.createElement(x.WorkItems)) })
      await flush()
      const chip = words(ui.root.find(n => n.props['data-testid'] === 'work-state' && n.props['data-kit'] === 'Chip')).trim()
      // the chat's row for the same record (its request has no answer yet, so the line shows while the work is open)
      const chat = stateOf({ requests: { q: { id: 'q', workItemId: item.work_item_id, state: 'working' } },
        work: { [item.work_item_id]: { state, stopping } } }, 'q')
      const said = chat.stopping || chat.line || chat.stopped
      const own = stateOfItem(item)
      assert.equal(chip, en[own.word], `${state} stopping=${stopping}: the window draws the table's word`)
      if (said) assert.equal(en[said], chip, `${state} stopping=${stopping}: the chat's line says what the window says`)
      else assert.ok(['done', 'failed'].includes(state), `${state}: only Done and Failed have no word on the chat's line`)
      await act(async () => { ui.unmount() })
    }
  }
})

test('one read: the open states are the registry\'s `open` group', () => {
  const open = stores.items['work.items'].states.open
  const finished = stores.items['work.items'].states.finished
  assert.deepEqual(STATES.filter(s => stateOfItem({ state: s }).open), open)
  assert.deepEqual(STATES.filter(s => !stateOfItem({ state: s }).open), finished)
  assert.deepEqual([...open, ...finished].sort(), [...STATES].sort())
  // a state the table does not know: no word, not open (nothing is made up)
  const unknown = stateOfItem({ state: 'exploding' })
  assert.equal(unknown.word, null)
  assert.equal(unknown.open, false)
  assert.equal(stateOfItem({ state: 'done', stopping: true }).stopping, false, 'a finished work is never Stopping')
})

test('one read: the rows of the one read are read-only: a screen cannot change a row or its state words', () => {
  const got = shownOf({ items: [RUNNING], running: 1 })
  assert.throws(() => { got.items[0].state = 'stopped' }, TypeError)
  assert.throws(() => { got.items[0].stateWord.word = 'hud.work.state.done' }, TypeError)
  assert.throws(() => { got.items.push(DONE) }, TypeError)
  assert.throws(() => { got.running = 9 }, TypeError)
  assert.equal(got.items[0].stateWord.word, 'hud.work.state.running')
})

test('one read: an answer of a read asked before a change of access is never drawn; the record clears at once', async () => {
  const answers = []
  const client = { items: () => new Promise(resolve => answers.push(resolve)), decide: async () => ({}) }
  const record = createWorkRecord(client)
  record.reread()
  await Promise.resolve(); await Promise.resolve()
  assert.equal(answers.length, 1)
  // the old read's answer arrives in the same moment as the change: it is never drawn after it
  answers[0]({ items: [RUNNING], running: 1 })
  record.accessChanged()
  assert.equal(record.get().got, null)
  for (let i = 0; i < 5; i++) await Promise.resolve()
  assert.equal(record.get().got, null, 'the old answer is not drawn')
  assert.equal(answers.length, 2)
  answers[1]({ items: [], running: 0 })
  for (let i = 0; i < 5; i++) await Promise.resolve()
  assert.equal(record.get().got.running, 0)
})

test('a change of the team clears both lists and the corner at once, even with an earlier read still in flight', async () => {
  const responses = []
  const backend = { request() { return new Promise(resolve => responses.push(resolve)) } }
  const x = load()
  const live = reader()
  const answer = (body) => {
    for (const reply of responses.splice(0)) reply({ ok: true, status: 200, json: async () => body })
  }
  let ui
  await act(async () => {
    ui = mount(x, createWorkClient({ backend }), live, React.createElement(x.WorkItems), React.createElement(x.WorkItems),
      React.createElement(x.WorkLauncher, { open: false, onOpen() {} }))
  })
  await flush()
  await act(async () => { answer({ items: [RUNNING], running: 1, rows: [{ id: 'a1' }], count: 1 }) })
  await flush()
  const button = () => ui.root.findAllByType('button').find(n => n.props['data-testid'] === 'work-launcher')
  const lists = () => ui.root.findAllByType('div').filter(n => n.props['data-testid'] === 'work-items')
  assert.equal(lists().length, 2)
  assert.ok(lists().every(n => /Solar tenders.*\$0\.25/.test(words(n))))
  assert.equal(button().props['data-count'], '1')
  await act(async () => { live.note('work.items'); live.note('actions.waiting') })
  await flush()
  assert.equal(responses.length, 2)
  await act(async () => { live.note('team.members') })
  assert.ok(lists().every(n => !/Solar tenders|\$0\.25/.test(words(n))))
  assert.equal(button().props['data-count'], undefined)
  await flush()
  assert.equal(responses.length, 2, 'the next read waits for the one that is out')
  await act(async () => { answer({ items: [RUNNING], running: 1, rows: [{ id: 'a1' }], count: 1 }) })
  await flush()
  assert.ok(lists().every(n => !/Solar tenders/.test(words(n))), 'an answer asked for before the change is never drawn')
  assert.equal(button().props['data-count'], undefined)
  await act(async () => { answer({ items: [], running: 0, rows: [], count: 0 }) })
  await flush()
  assert.ok(lists().every(n => /Nothing running/.test(words(n))))
  assert.equal(button().props['data-count'], '0')
})

test('case 6: no screen writes a count of its own; the corner and the windows read the one record', () => {
  const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8')
  assert.doesNotMatch(src('../HudScreen.jsx'), /count: 0/)
  assert.doesNotMatch(src('../HudCorner.jsx'), /count: 0/)
  assert.match(src('../HudCorner.jsx'), /<WorkLauncher open=\{!!work\.open\} onOpen=\{work\.onOpen\} \/>/)
  assert.match(src('../HudScreen.jsx'), /check=\{checkNews \? check : null\} onOpenCheck=\{openCheck\}/)
  assert.match(src('../../shell/workspace/WorkspaceWindows.jsx'), /<WorkItems key=\{workspace\?\.id\} check=\{check\} onOpenCheck=\{onOpenCheck\} onOpenChat=/)
  assert.match(src('../../shell/workspace/BackgroundWindow.jsx'), /<WorkItems fold onOpenChat=\{onOpenChat\} \/>/)
  assert.doesNotMatch(src('../../shell/workspace/BackgroundWindow.jsx'), /\/background\/jobs|client\.jobs|retry|createWorkClient/)
  for (const part of ['../HudScreen.jsx', '../../shell/workspace/PhoneChat.jsx', './WorkLauncher.jsx', './WorkItems.jsx'])
    assert.doesNotMatch(src(part), /createWorkClient|\.items\(\)|\.counts\(\)/, `${part} reads work only through the one record`)
  assert.match(src('../../shell/workspace/WorkspaceProvider.jsx'), /<WorkRecordProvider client=\{work\}>/)
})

test('an unread list is never empty, both tabs recover when the person presses Try again', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const x = load()
  const tabs = []
  let back = false
  for (const first of [true, false]) {
    const live = reader()
    let initial = first
    const client = { async items() {
      if (back) return { items: [], running: 0 }
      if (!initial) return { unavailable: ['items'] }
      initial = false
      return { items: [WAITING, RUNNING], running: 2 }
    } }
    let ui
    await act(async () => { ui = mount(x, client, live, React.createElement(x.WorkItems)) })
    await act(async () => { live.note('work.items') })
    tabs.push(ui)
    const text = words(ui.toJSON())
    assert.match(text, /Not updated/)
    assert.doesNotMatch(text, /Nothing running|Approve|\$0\.25/)
    assert.equal(text.includes('Market study'), first)
  }
  // nothing polls: the list stays as it was until the person presses Try again
  await act(async () => { t.mock.timers.tick(13000) })
  for (const ui of tabs) assert.match(words(ui.toJSON()), /Not updated/)
  back = true
  for (const ui of tabs) {
    const again = ui.root.findAllByType('button').filter(n => n.props['data-testid'] === 'work-try-again')
    assert.equal(again.length, 1)
    await act(async () => { again[0].props.onClick() })
  }
  for (const ui of tabs) {
    assert.match(words(ui.toJSON()), /Nothing running/)
    assert.doesNotMatch(words(ui.toJSON()), /Not updated|Market study/)
    await act(async () => { ui.unmount() })
  }
})

test('a partial answer uses fresh rows and a refusal clears the snapshot', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  for (const status of [401, 403]) {
    const x = load()
    const live = reader()
    const client = fakeClient([{ items: [RUNNING], running: 1 },
      { items: [{ ...WAITING, cost_usd: 99 }], running: 1, unavailable: ['costs'] }])
    let ui
    await act(async () => { ui = mount(x, client, live, React.createElement(x.WorkItems)) })
    await act(async () => { live.note('work.items') })
    const text = words(ui.toJSON())
    assert.match(text, /Not updated/)
    assert.match(text, /Market study/)
    assert.doesNotMatch(text, /Solar tenders|Approve|\$/)
    client.items = async () => { throw Object.assign(new Error(), { status }) }
    await act(async () => { live.note('work.items') })
    assert.doesNotMatch(words(ui.toJSON()), /Market study|Not updated/)
    await act(async () => { ui.unmount() })
  }
})

test('a refused read takes the rows and their rights away; the next change reads again', async () => {
  const pending = []
  const record = createWorkRecord({ items: () => new Promise((resolve, reject) => pending.push({ resolve, reject })) })
  const settle = async () => { for (let i = 0; i < 6; i++) await Promise.resolve() }
  record.reread(); await settle()
  pending[0].resolve({ items: [WAITING], running: 1 }); await settle()
  assert.equal(record.get().got.items.length, 1)
  record.reread(); record.reread(); await settle()
  assert.equal(pending.length, 2, 'asked twice, read once')
  pending[1].reject({ status: 403 }); await settle()
  assert.equal(record.get().got, null)
  assert.equal(record.get().problem.status, 403)
  assert.equal(pending.length, 2)
})

test('a counter that comes back reads nothing; rows the person opens are read once more, for what a running job cost', async () => {
  const x = load()
  const client = { ...fakeClient([{ items: [RUNNING], running: 1 }]), waiting: async () => { client.calls.push(['waiting']); return { rows: [], count: 0 } } }
  const live = reader()
  let ui
  const show = (...parts) => act(async () => {
    const tree = React.createElement(x.LiveProvider, { reader: live }, React.createElement(x.WorkRecordProvider, { client }, ...parts))
    if (ui) ui.update(tree); else ui = create(tree)
  })
  const corner = key => React.createElement(x.WorkLauncher, { key, open: false, onOpen() {} })
  await show(corner('home')); await flush()
  assert.deepEqual(client.calls, [['waiting']])
  await show(corner('chat')); await flush()
  await show(); await flush()
  await show(corner('home')); await flush()
  assert.deepEqual(client.calls, [['waiting']], 'the notes keep it current')
  await show(); await flush()
  await act(async () => { live.note('actions.waiting') }); await flush()
  assert.equal(client.calls.length, 1, 'nobody shows it, so nothing is read')
  await show(corner('home')); await flush()
  assert.equal(client.calls.length, 2, 'the change is read when it is shown again')
  for (const key of ['a', 'b']) { await show(React.createElement(x.WorkItems, { key })); await flush() }
  assert.deepEqual(client.calls.slice(2), [['items'], ['items']])
  await act(async () => ui.unmount())
})

test('case 4: the Work window stops the job once on two clicks and refreshes the count', async () => {
  const x = load()
  const calls = []
  let ended = false
  const backend = { async request(path, init) {
    calls.push([path, init?.body])
    if (init) ended = true
    const item = { ...RUNNING, job: 'approval/1', state: ended ? 'stopped' : 'running', can_stop: !ended }
    const withoutCard = { ...RUNNING, job: null, work_item_id: 'w3', can_stop: true }
    return { ok: true, json: async () => ({ items: [item, withoutCard], running: ended ? 1 : 2 }) }
  } }
  let ui
  await act(async () => { ui = mount(x, createWorkClient({ backend }), reader(), React.createElement(x.WorkItems)) })
  await flush()
  const stops = () => ui.root.findAllByType('button').filter(n => n.props['data-testid'] === 'work-stop')
  assert.equal(stops().length, 1)
  const click = stops()[0].props.onClick
  await act(async () => { await Promise.all([click(), click()]) })
  await flush()
  assert.deepEqual(calls, [['/background/jobs', undefined], ['/brain/v2/actions/approval%2F1/job', '{"do":"stop"}'],
    ['/background/jobs', undefined]])
  assert.equal(stops().length, 0)
  assert.equal(ui.root.findByProps({ 'data-testid': 'work-items' }).props['data-running'], 1)
  await act(async () => ui.unmount())
})
