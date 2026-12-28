// The history screen, rendered for real against a fake history API: the chat list, a
// chat with an older page, a reply that did not finish (no Retry here, no half answer shown as an
// answer), a saved result reopened (no work runs again), sharing by the author only, and Hebrew
// right to left.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import vm from 'node:vm'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import React from 'react'
import { act, create } from 'react-test-renderer'
import { readFileSync } from 'node:fs'

const require = createRequire(import.meta.url)
const root = fileURLToPath(new URL('../../..', import.meta.url))
const en = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
const bundle = await build({
  stdin: { resolveDir: root, loader: 'js', contents: "export { default as HistoryScreen } from './src/components/history/HistoryScreen.jsx'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', loader: { '.css': 'empty' },
  external: ['react', 'react/jsx-runtime', 'react-i18next'],   // the outcome words (components/ChatOutcome.jsx): keys here
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /^react-dom$|^react-i18next$|\/(supabase|api|backend)$/ }, a => ({ path: a.path.split('/').pop(), namespace: 'fake' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, a => ({ contents: {
      'react-dom': 'export const createPortal = node => node',
      // the shell's words, as the app's translation function gives them
      'react-i18next': `const en = ${JSON.stringify(en)}; const t = (key, vars) => String(en[key] ?? key).replace(/{{(\\w+)}}/g, (m, k) => vars?.[k] ?? m); export const useTranslation = () => ({ t, i18n: { language: "en" } }); export const initReactI18next = { type: "3rdParty", init() {} }`,
      supabase: 'export const supabase = {}',
      backend: "export const BACKEND = 'https://api.kalmex.test'; export const WS_URL = 'wss://api.kalmex.test/ws/chat'",
      api: 'export const backendJson = async () => { throw new Error("use the fake api prop") }; export const authFetch = backendJson',
    }[a.path] }))
  } }],
})

function load(search = '') {
  const context = vm.createContext({
    module: { exports: {} }, require, console, AbortController, Date, JSON, Promise, Intl, URLSearchParams, setTimeout, clearTimeout,
    process: { env: { NODE_ENV: 'development' } }, WeakSet, Object, Symbol,
    window: { location: { search, pathname: '/history' }, localStorage: { getItem: () => null, setItem() {} } },
    navigator: { language: 'en-US' }, crypto: { randomUUID: () => '00000000-0000-4000-8000-000000000123' },
  })
  context.exports = context.module.exports
  vm.runInContext(bundle.outputFiles[0].text, context)
  return context.module.exports
}

const HALF = 'The week went well in the first half'
const msg = (n, extra = {}) => ({ id: `t${n}:message`, turn_id: `t${n}`, role: 'user', mine: true, content: `Question ${n}`,
  created_at: '2026-10-17T09:00:00Z', state: 'done', pending: false, can_retry: false, ...extra })
const reply = (n, extra = {}) => ({ id: `t${n}:reply`, turn_id: `t${n}`, role: 'assistant', complete: true, content: `Answer ${n}`,
  created_at: '2026-10-17T09:00:00Z', ...extra })

function fakeApi({ canWrite = true } = {}) {
  const calls = []
  let retried = false
  const head = { id: 'c1', title: 'Weekly numbers', shared: false, can_write: canWrite, message_count: 7,
    results: [{ id: 'r1', kind: 'report', title: 'Sales report for last week', completed_at: '2026-10-17T10:00:00Z' }] }
  const newest = () => ({ messages: retried
    ? [msg(2), reply(2), msg(3, { state: 'failed' }), { id: 't3:reply', turn_id: 't3', role: 'error', complete: false, content: 'did not finish', retried_by: 't4' },
       msg(4), reply(4, { content: 'Two good weeks.' })]
    : [msg(2), reply(2), msg(3, { state: 'failed' }), { id: 't3:reply', turn_id: 't3', role: 'error', complete: false,
       content: HALF, can_retry: canWrite }],
    next_before: 'cursor-1', message_count: 7, can_write: canWrite })
  return {
    calls,
    listThreads: async a => { calls.push(['threads', a]); return { threads: [{ id: 'c1', title: 'Weekly numbers', shared: false, last_message_at: '2026-10-17T09:00:00Z' }], next_offset: null } },
    outcome: async id => { calls.push(['thread', id]); return { state: 'open', head: { ...head } } },
    restore: async id => { calls.push(['restore', id]); return true },
    messagesPage: async (id, before) => { calls.push(['page', before || null]); return before ? { messages: [msg(1), reply(1)], next_before: null } : newest() },
    shareThread: async (id, shared) => { calls.push(['share', shared]); return { shared } },
    listResults: async () => ({ results: [{ id: 'r1', kind: 'report', title: 'Sales report for last week', cost_usd: 0.0421, shared: false, completed_at: '2026-10-17T10:00:00Z' }], next_offset: null }),
    // a Result by its id: { state: 'open', value } or the one outcome (lib/historyApi.js, lib/chatOutcome.js)
    openResult: async id => { calls.push(['result', id]); return { state: 'open', value: { id, kind: 'report', title: 'Sales report for last week', answer: '# Sales\n\nThursday was best.',
      model: 'claude-opus-5-5', cost_usd: 0.0421, cost_basis: 'measured', completed_at: '2026-10-17T10:00:00Z', shared: false, can_share: true,
      inputs: { owner_request: 'Write a report on our sales for last week, one page long.' } } } },
    shareResult: async (id, shared) => ({ shared }),
    retryMessage: async (cid, turn, fresh, onText) => { calls.push(['retry', turn, fresh]); onText('Two good'); retried = true; return { reply: 'Two good weeks.' } },
  }
}

const words = node => node.children.map(c => (typeof c === 'string' ? c : words(c))).join(' ')
const buttons = (ui, wanted) => ui.root.findAll(n => n.type === 'button' && words(n).includes(wanted))
// a chat or a result is a compact row: the whole row opens it
const rows = (ui) => ui.root.findAll(n => n.type === 'a' && n.props['data-thread'] && n.props.onClick)
const all = ui => JSON.stringify(ui.toJSON())
const flush = () => act(async () => { for (let i = 0; i < 10; i++) await Promise.resolve() })

test('a chat opens with its newest page, loads the older one, and a reply that did not finish says so, with no Retry', async () => {
  const { HistoryScreen } = load()
  const api = fakeApi()
  let ui
  await act(async () => { ui = create(React.createElement(HistoryScreen, { api, lang: 'en' })) })
  await flush()
  assert.match(all(ui), /Weekly numbers/)
  await act(async () => rows(ui)[0].props.onClick())
  await flush()
  const text = all(ui)
  assert.match(text, /Question 2/); assert.match(text, /Answer 2/)
  assert.match(text, /This reply did not finish/)
  assert.doesNotMatch(text, new RegExp(HALF), 'the half reply is not shown at all')
  assert.equal(buttons(ui, 'Retry').length, 0, 'History is read only: no Retry (it is retried in the chat, B1)')
  // the older page goes in front
  await act(async () => buttons(ui, 'Load earlier messages')[0].props.onClick())
  await flush()
  const order = ui.root.findAll(n => n.type === 'li' && n.props['data-line']).map(n => words(n))
  assert.ok(order.findIndex(w => w.includes('Question 1')) < order.findIndex(w => w.includes('Question 2')))
  assert.match(all(ui), /This is the start of the conversation/)
  assert.equal(api.calls.filter(c => c[0] === 'retry').length, 0)
  await act(async () => ui.unmount())
})

test('a shared chat is read only for everyone but its author', async () => {
  const { HistoryScreen } = load()
  const api = fakeApi({ canWrite: false })
  let ui
  await act(async () => { ui = create(React.createElement(HistoryScreen, { api, lang: 'en' })) })
  await flush()
  await act(async () => rows(ui)[0].props.onClick())
  await flush()
  assert.match(all(ui), /Read only: shared by its author/)
  assert.equal(buttons(ui, 'Share with my business').length, 0)
  assert.equal(buttons(ui, 'Retry').length, 0)
  await act(async () => ui.unmount())
})

test('the author shares a chat, and a saved result reopens with what was asked, its model and cost', async () => {
  const { HistoryScreen } = load()
  const api = fakeApi()
  let ui
  await act(async () => { ui = create(React.createElement(HistoryScreen, { api, lang: 'en' })) })
  await flush()
  await act(async () => rows(ui)[0].props.onClick())
  await flush()
  await act(async () => buttons(ui, 'Share with my business')[0].props.onClick())
  await flush()
  assert.deepEqual(api.calls.find(c => c[0] === 'share'), ['share', true])
  assert.equal(buttons(ui, 'Make private').length, 1)
  await act(async () => buttons(ui, 'Sales report for last week')[0].props.onClick())
  await flush()
  const text = all(ui)
  assert.match(text, /Thursday was best/)
  assert.match(text, /Write a report on our sales for last week/)
  assert.match(text, /claude-opus-5-5/)
  assert.match(text, /\$0\.04\b/)      // the one cost format (lib/format.js formatCost): whole cents from one cent up
  assert.match(text, /Opening it again costs nothing/)
  assert.equal(api.calls.filter(c => c[0] === 'retry').length, 0, 'reopening runs nothing')
  await act(async () => ui.unmount())
})

test('in Hebrew the screen is right to left and speaks Hebrew', async () => {
  const { HistoryScreen } = load()
  let ui
  await act(async () => { ui = create(React.createElement(HistoryScreen, { api: fakeApi(), lang: 'he' })) })
  await flush()
  const rootDiv = ui.root.findAll(n => n.type === 'div' && n.props.dir)[0]
  assert.equal(rootDiv.props.dir, 'rtl')
  assert.equal(rootDiv.props.lang, 'he')
  assert.match(all(ui), /היסטוריה/)
  assert.match(all(ui), /השיחות שלי/)
  // the language is the shell's (My preferences, the login switch): no switch of its own here
  assert.equal(buttons(ui, 'English').length, 0)
  await act(async () => ui.unmount())
})

test('actual Results screen rows are native anchors with stable result addresses', async () => {
  const { HistoryScreen } = load('?tab=results')
  let ui
  await act(async () => { ui = create(React.createElement(HistoryScreen, { api: fakeApi(), lang: 'en' })) })
  await flush()
  const resultRows = ui.root.findAll(n => typeof n.type === 'string' && n.props['data-result'])
  assert.equal(resultRows.length, 1)
  for (const row of resultRows) {
    assert.equal(row.type, 'a')
    assert.match(row.props.href, /[?&]result=r1(?:&|$)/)
    assert.equal(typeof row.props.onClick, 'function')
  }
  await act(async () => ui.unmount())
})


test('twenty result rows use one list request and no detail requests', async () => {
  const { HistoryScreen } = load('?tab=results')
  const api = fakeApi()
  let requests = 0
  api.listResults = async () => { requests++; return { results: Array.from({ length: 20 }, (_, i) => ({
    id: `r${i}`, conversation_id: `c${i}`, report_title: `Report ${i}`, preview: `Plain preview ${i}`,
    conversation_title: `Source ${i}`, title: 'RAW JOB INSTRUCTIONS', completed_at: '2026-11-13T10:00:00Z',
  })), next_offset: null } }
  let ui
  try {
    await act(async () => { ui = create(React.createElement(HistoryScreen, { api, lang: 'en' })) })
    await flush()
    assert.equal(requests, 1)
    assert.equal(api.calls.filter(([kind]) => kind === 'result' || kind === 'thread').length, 0)
    assert.equal(ui.root.findAll(n => n.type === 'a' && n.props['data-result']).length, 20)
    assert.match(all(ui), /Report 19/)
    assert.match(all(ui), /Plain preview 19/)
    assert.match(all(ui), /Source 19/)
    assert.doesNotMatch(all(ui), /RAW JOB INSTRUCTIONS/)
  } finally { if (ui) await act(async () => ui.unmount()) }
})

// S18 - WORK-HANDOFF-S1-FIX2 (check CHECK-S1-FIX.md M-A): a saved result shows its request's settled ledger total as
// the server reads it (services/chat_history.py _cost_of, ledger.request_cost); with no charge recorded, or one still
// open, it shows no amount, never "$0.00 (no cost recorded)"
for (const [basis, line] of [['none', 'no cost recorded'], ['open', 'not settled yet']]) {
  test(`a saved result with no settled ledger total (${basis}) shows "${line}" and no amount`, async () => {
    const { HistoryScreen } = load()
    const api = fakeApi()
    const opened = api.openResult
    api.openResult = async id => ({ state: 'open', value: { ...(await opened(id)).value, cost_usd: null, cost_basis: basis } })
    let ui
    try {
      await act(async () => { ui = create(React.createElement(HistoryScreen, { api, lang: 'en' })) })
      await flush()
      await act(async () => rows(ui)[0].props.onClick())
      await flush()
      await act(async () => buttons(ui, 'Sales report for last week')[0].props.onClick())
      await flush()
      const cost = ui.root.find(n => n.props['data-testid'] === 'history-result-cost')
      assert.equal(words(cost).trim(), line)
      assert.equal(cost.props['data-basis'], basis)
      assert.doesNotMatch(all(ui), /\$0/)
    } finally { if (ui) await act(async () => ui.unmount()) }
  })
}

test("a saved result made by a request shows that request's ledger total as the server gives it", async () => {
  const { HistoryScreen } = load()
  const api = fakeApi()
  const opened = api.openResult
  api.openResult = async id => ({ state: 'open', value: { ...(await opened(id)).value, request_id: 'q1', cost_usd: 0.00264, cost_basis: 'measured' } })
  let ui
  try {
    await act(async () => { ui = create(React.createElement(HistoryScreen, { api, lang: 'en' })) })
    await flush()
    await act(async () => rows(ui)[0].props.onClick())
    await flush()
    await act(async () => buttons(ui, 'Sales report for last week')[0].props.onClick())
    await flush()
    const cost = ui.root.find(n => n.props['data-testid'] === 'history-result-cost')
    assert.equal(words(cost).replace(/\s+/g, ' ').trim(), '$0.0026 (measured)')   // the figure is its own data part
  } finally { if (ui) await act(async () => ui.unmount()) }
})

// S14 - CHAT-TRASH-LAND-FIX (check M2): History opens a chat through the one outcome (lib/chatOutcome.js) and draws a
// gone chat only with ChatOutcome: in my trash with Restore (Restore opens it), or not found with no Restore
for (const [state, restorable] of [['trashed', true], ['not_found', false]]) {
  test(`a chat that cannot be opened (${state}) shows the one outcome line${restorable ? ' with Restore' : ''}`, async () => {
    const { HistoryScreen } = load()
    const api = fakeApi()
    let now = { state }
    const open = api.outcome
    api.outcome = async id => (now.state === 'open' ? open(id) : (api.calls.push(['thread', id]), now))
    api.restore = async id => { api.calls.push(['restore', id]); now = { state: 'open' }; return true }
    let ui
    await act(async () => { ui = create(React.createElement(HistoryScreen, { api, lang: 'en' })) })
    await flush()
    await act(async () => rows(ui)[0].props.onClick())
    await flush()
    const line = ui.root.findAll(n => typeof n.type === 'string' && n.props['data-testid'] === 'chat-outcome')
    assert.equal(line.length, 1)
    assert.equal(line[0].props['data-outcome'], state)
    assert.ok(all(ui).includes(en[`chat.outcome.${state === 'trashed' ? 'trashed' : 'notFound'}`]))
    assert.doesNotMatch(all(ui), /Not found in this business|Question 2/, 'no raw error and no messages')
    const restore = ui.root.findAll(n => typeof n.type === 'string' && n.props['data-testid'] === 'chat-outcome-restore' && n.props.onClick)
    assert.equal(restore.length, restorable ? 1 : 0)
    if (restorable) {
      await act(async () => restore[0].props.onClick())
      await flush()
      assert.ok(api.calls.some(c => c[0] === 'restore'))
      assert.match(all(ui), /Question 2/, 'restored: the chat opens')
    }
  })
}

// S14 - CHAT-TRASH-LAND-FIX (check M3): a saved Result that cannot be given (its chat in the trash, another business,
// no such Result) shows the one outcome line, the same for everyone, with a way to the Trash; never the server's words
test('a saved Result that cannot be given shows the one unavailable line with Open Trash', async () => {
  const { HistoryScreen } = load('?tab=results')
  const api = fakeApi()
  api.openResult = async id => { api.calls.push(['result', id]); return { state: 'unavailable' } }
  let trash = 0
  let ui
  await act(async () => { ui = create(React.createElement(HistoryScreen, { api, lang: 'en', onOpenTrash: () => { trash += 1 } })) })
  await flush()
  const resultLinks = ui.root.findAll(n => typeof n.type === 'string' && typeof n.props.href === 'string' && n.props.href.includes('result=') && n.props.onClick)
  assert.ok(resultLinks.length, 'a link to a saved Result')
  await act(async () => resultLinks[0].props.onClick({ preventDefault() {}, button: 0 }))
  await flush()
  const line = ui.root.findAll(n => typeof n.type === 'string' && n.props['data-testid'] === 'chat-outcome')
  assert.equal(line.length, 1)
  assert.equal(line[0].props['data-outcome'], 'unavailable')
  assert.ok(all(ui).includes(en['chat.outcome.unavailable']))
  assert.doesNotMatch(all(ui), /Not found in this business/)
  const toTrash = ui.root.findAll(n => typeof n.type === 'string' && n.props['data-testid'] === 'chat-outcome-trash' && n.props.onClick)
  assert.equal(toTrash.length, 1)
  await act(async () => toTrash[0].props.onClick())
  assert.equal(trash, 1)
})

// CHECK-S1 High 3: the lists computed the shared refusal line and then drew "Could not load. Try again." instead.
// Every way a list request can fail draws the line the shared selection chose, with its Try again.
const RAW = 'raw-server-words@example.test'
const transports = {
  coded: () => Object.assign(new Error(RAW), { status: 503, code: 'history_unavailable', detail: RAW }),
  uncoded: () => Object.assign(new Error(RAW), { status: 500, detail: RAW }),
  network: () => Object.assign(new Error(RAW), { status: 0 }),
  empty: () => Object.assign(new Error(''), { status: 500 }),
  unknown: () => Object.assign(new Error(RAW), { status: 503, code: 'not_a_code_kalmex_has', detail: RAW }),
}
for (const [tab, call, fallback] of [['mine', 'listThreads', 'refusal.fallback.historyList'], ['results', 'listResults', 'refusal.fallback.historyResults']]) {
  for (const [mode, fail] of Object.entries(transports)) {
    test(`the ${tab} list draws the shared refusal line on a ${mode} failure, and Try again reloads it`, async () => {
      const { HistoryScreen } = load(`?tab=${tab}`)
      const api = fakeApi()
      let calls = 0
      const ok = api[call]
      api[call] = async (...a) => { calls++; if (calls === 1) throw fail(); return ok(...a) }
      let ui
      try {
        await act(async () => { ui = create(React.createElement(HistoryScreen, { api, lang: 'en' })) })
        await flush()
        const expected = en[mode === 'coded' ? 'refusal.code.history_unavailable' : fallback]
        const alert = ui.root.findAll(n => n.type === 'div' && n.props.role === 'alert')
        assert.equal(alert.length, 1)
        assert.equal(words(alert[0]).includes(expected), true, words(alert[0]))
        assert.doesNotMatch(all(ui), /Could not load|raw-server-words/)
        await act(async () => buttons(ui, 'Try again')[0].props.onClick())
        await flush()
        assert.ok(calls >= 2)
        assert.equal(ui.root.findAll(n => n.type === 'div' && n.props.role === 'alert').length, 0)
      } finally { if (ui) await act(async () => ui.unmount()) }
    })
  }
}

test('a chat or a result that cannot be opened draws the shared line with Try again, never the server words', async () => {
  for (const [search, call, key] of [['?thread=c1', 'outcome', 'refusal.fallback.historyThread'], ['?result=r1', 'openResult', 'refusal.fallback.historyResult']]) {
    const { HistoryScreen } = load(search)
    const api = fakeApi()
    api[call] = async () => { throw Object.assign(new Error(RAW), { status: 503 }) }
    let ui
    try {
      await act(async () => { ui = create(React.createElement(HistoryScreen, { api, lang: 'en' })) })
      await flush()
      assert.match(all(ui), new RegExp(en[key].replace(/[.?]/g, '\\$&')))
      assert.doesNotMatch(all(ui), /raw-server-words/)
      assert.equal(buttons(ui, 'Try again').length, 1)
    } finally { if (ui) await act(async () => ui.unmount()) }
  }
})

test('Continue this chat selects only a writable thread, never Trash, a shared read-only chat or a result', async () => {
  for (const mode of ['mine', 'trashed', 'not_found', 'read-only', 'result']) {
    const { HistoryScreen } = load(mode === 'result' ? '?result=r1' : '?thread=c1')
    const api = fakeApi({ canWrite: mode !== 'read-only' })
    if (['trashed', 'not_found'].includes(mode)) api.outcome = async () => ({ state: mode })
    let ui, selected
    try {
      await act(async () => { ui = create(React.createElement(HistoryScreen, { api, onContinue: id => { selected = id } })) })
      await flush()
      const actions = buttons(ui, 'Continue this chat')
      assert.equal(actions.length, mode === 'mine' ? 1 : 0, mode)
      if (mode === 'mine') {
        await act(async () => actions[0].props.onClick())
        assert.equal(selected, 'c1')
      }
      if (mode === 'trashed' || mode === 'not_found') {
        assert.equal(buttons(ui, 'Try again').length, 0)
        assert.match(all(ui), new RegExp('data-outcome":"' + mode))
      }
    } finally { if (ui) await act(async () => ui.unmount()) }
  }
})

test('older page retry keeps the cursor and existing messages, refusals stop', async () => {
  for (const status of [403, 404, 503]) {
    const { HistoryScreen } = load('?thread=c1')
    const api = fakeApi()
    const page = api.messagesPage
    const cursors = []
    api.messagesPage = async (id, before) => {
      if (before && cursors.push(before) === 1) throw { status }
      return page(id, before)
    }
    let ui
    try {
      await act(async () => { ui = create(React.createElement(HistoryScreen, { api })) })
      await act(async () => buttons(ui, 'Load earlier messages')[0].props.onClick())
      assert.match(all(ui), /Question 2/)
      assert.equal(buttons(ui, 'Load earlier messages').length, 0)
      const retry = buttons(ui, 'Try again')
      assert.equal(retry.length, status === 503 ? 1 : 0)
      if (retry.length) {
        await act(async () => retry[0].props.onClick())
        assert.deepEqual(cursors, ['cursor-1', 'cursor-1'])
        assert.match(all(ui), /Question 1/)
      }
    } finally { if (ui) await act(async () => ui.unmount()) }
  }
})

test('leaving History aborts the active read', async () => {
  for (const [search, method] of [['', 'listThreads'], ['?tab=results', 'listResults'], ['?thread=c1', 'outcome'], ['?result=r1', 'openResult']]) {
    const { HistoryScreen } = load(search)
    const api = fakeApi()
    let signal, ui
    api[method] = (_, s) => { signal = s; return new Promise(() => {}) }
    await act(async () => { ui = create(React.createElement(HistoryScreen, { api })) })
    assert.equal(signal.aborted, false)
    await act(async () => ui.unmount())
    assert.equal(signal.aborted, true)
  }
})
