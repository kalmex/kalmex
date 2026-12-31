// The two model screens in a real browser, on the views the backend builds
// (test-fixtures/model-views.json, services/ai/model_view.py over the real catalogue; backend/tests/test_model_view.py
// holds the file equal to a fresh build). The real chat screen with its quick select (hud/chat2/ChatScreen.jsx,
// QuickSelect.jsx) and the real AI models window (shell/workspace/ModelsWindow.jsx); only the backend's answers are
// fixed here, and every request the screens send is kept in window.__calls. No backend or provider call.
//   ?view=quick|menu  &scenario=owner|member|measured|moved|refused (three answers another model gave)
// &chat=modern|phone  &on=website (not on the person's own computer)  &reply=handover (the reply
//   was handed over, its routing as the conversation records it)
import React from 'react'
import { createRoot } from 'react-dom/client'
import { KalmexProvider, Page } from '@kalmex/ui/react'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import { createAppFormats } from '../src/shell/i18n/format.js'
import ChatScreen from '../src/hud/chat2/ChatScreen.jsx'
import { ModelsWindow } from '../src/shell/workspace/ModelsWindow.jsx'
import { WorkspaceContext } from '../src/shell/workspace/WorkspaceProvider.jsx'
import VIEWS from './model-views.json'

const i18n = initI18n({ language: 'en' })
const query = new URLSearchParams(location.search)
const scenario = query.get('scenario') || 'owner'
const phone = query.get('chat') === 'phone'
const TEST_PERSON = 'p1'
const setting = VIEWS[scenario]
const owner = scenario !== 'member'
const calls = []
window.__calls = calls

let seq = 0
const ev = (type, request_id, data) => ({ seq: ++seq, type, request_id, at: '2026-11-28T09:00:00Z', data })
const refusedRouting = (first) => ({ conversation: 'gpt-6.2-sol@low', reason: first ? 'fallback' : 'conversation_fixed',
  fallback_from: first ? 'claude-sonnet-5-5' : null, retries: 0, tainted: false, outside: false,
  dropped: [{ layer: 'person', model: 'claude-sonnet-5-5', reason: 'no_credit' }] })
const refusedFrames = () => [['Hello', 'Good morning.'], ['What is two plus two?', 'Four.'], ['And three plus three?', 'Six.']]
  .flatMap(([message, text], i) => [
    ev('request.received', `r${i + 1}`, { message, request_seq: i + 1, author_id: TEST_PERSON, origin: 'person', origin_ref: null }),
    ev('request.outcome', `r${i + 1}`, { outcome: 'answer', basis: 'social', routing: refusedRouting(i === 0) }),
    ev('answer.committed', `r${i + 1}`, { kind: 'answer', text, written_by: 'conversation', work_item_id: null, form: null,
      control: null, cannot: null, notes: null, links: null, outputs: null, reply_to_seq: i + 1 }),
    ev('request.state', `r${i + 1}`, { state: 'answered', failure: null }),
  ])
const frames = scenario === 'refused' ? refusedFrames() : [
  ev('request.received', 'r1', { message: 'What is on my calendar tomorrow?', request_seq: 1, author_id: TEST_PERSON, origin: 'person', origin_ref: null }),
  ev('request.outcome', 'r1', { outcome: 'answer', basis: 'social', routing: query.get('reply') === 'handover'
    ? { conversation: 'claude-haiku-5-5@low', reason: 'fallback', fallback_from: 'claude-sonnet-5-5@low', retries: 0,
      tainted: false, outside: false, chosen: 'chosen_by_person',
      dropped: [{ layer: 'chat', model: 'claude-sonnet-5-5', reason: 'paused' }] }
    : { conversation: 'claude-sonnet-5-5@low', reason: 'conversation_fixed', fallback_from: null, retries: 0,
      tainted: false, outside: false } }),
  ev('answer.committed', 'r1', { kind: 'answer', text: 'Two meetings: the supplier call at ten and the team review at three.',
    written_by: 'conversation', work_item_id: null, form: null, control: null, cannot: null, notes: null, links: null,
    outputs: null, reply_to_seq: 1 }),
  ev('request.state', 'r1', { state: 'answered', failure: null }),
]
const json = (status, body) => new Response(body === null ? null : JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json' } })
const stream = () => new Response(new ReadableStream({
  start(controller) {
    controller.enqueue(new TextEncoder().encode([{ type: 'ready', after: 0 }, ...frames]
      .map(f => `data: ${JSON.stringify(f)}\n\n`).join('')))
  },
}))
const NAMES = Object.fromEntries(setting.models.map(m => [m.id, m.label]))
const LISTS = {
  providers: Object.fromEntries(setting.providers.map(p => [p.provider, { name: p.name, connected: p.held,
    list_read_at: p.held ? '2026-11-28T07:00:00Z' : null }])),
  models: setting.models.filter(m => m.status === 'current').map(m => ({ id: m.id, provider: m.provider, name: NAMES[m.id], state: 'current' })),
  can_change: owner, cost_currency: 'USD', local_saved: false,
}

const backend = {
  async json(path) {
    calls.push(['GET', path])
    if (path.endsWith('/availability')) return { enabled: true }
    if (path === '/history/resume?compact=true') return { thread: { id: 'chat-1' } }
    if (path.endsWith('/messages')) return { messages: [] }
    return {}
  },
  async request(path, init = {}) {
    const method = init.method || 'GET'
    calls.push([method, path, init.body ? JSON.parse(init.body) : null])
    if (path.endsWith('/warm')) return json(204, null)
    if (path.includes('/stream')) return stream()
    if (path === '/models' || path.startsWith('/models?')) return json(200, setting)
    if (path.startsWith('/models/')) {
      const body = init.body ? JSON.parse(init.body) : {}
      if (scenario === 'refused' && method === 'PUT') {          // saved: the next read of the view has the new choice
        const kind = setting.kinds.find(k => path.endsWith(`/${k.kind}`))
        kind.values.person = body.model
        kind.resolved = { model: body.model, layer: 'person', dropped: [] }
      }
      return json(200, { model: body.model || null, saved: true })
    }
    if (path === '/ai/models') return json(200, LISTS)
    if (path === '/ai/keys/anthropic/test') return json(200, { state: 'ok' })
    if (path === '/ai/models/refresh') return json(200, { ...LISTS, refresh: Object.fromEntries(setting.providers.map(p => [p.provider, { ok: query.get('lists') !== 'fail' }])) })
    if (path.startsWith('/ai/requests')) return json(200, { items: [], next_offset: null, cost_currency: 'USD', scope: owner ? 'business' : 'member' })
    if (path === '/ai/local/detect' && query.get('detect')) return json(200, { state: query.get('detect'), code: 'key_wanted', runtime: '', models: [], other: [], count: 0 })
    if (path === '/ai/local') return json(200, { self_hosted: query.get('on') !== 'website', default_address: 'http://127.0.0.1:11434/v1', address: '', model: '', saved: false, allowed: owner, key_set: false, jobs: [], running: [] })
    if (!init.body) return stream()
    return json(202, { request_id: JSON.parse(init.body).id, seq, replay: false, writer: 'started' })
  },
}

const KEYS = { can_change: owner, vault: { configured: true }, connections: [['ANTHROPIC_API_KEY', 'anthropic'], ['OPENAI_API_KEY', 'openai'], ['GOOGLE_API_KEY', 'google']]
  .map(([name, provider]) => ({ name, set: setting.providers.some(p => p.provider === provider && p.held), value_hint: '1234', updated_at: '2026-11-28T07:00:00Z' })) }
const workspace = { id: 'ws-1', name: 'Harbor Studio', role: owner ? 'owner' : 'member', country: 'US', currency: 'USD' }
const context = { status: 'ready', detail: '', offline: false, workspace, workspaces: [workspace],
  formats: createAppFormats({ language: 'en', country: 'US', currency: 'USD' }), backend, settings: { async connections() { return KEYS } }, client: { async deleted() { return [] } },
  switching: null, ready: true, retry() {}, async openBusiness() {}, async createBusiness() {} }

function Screen() {
  if (query.get('view') === 'menu') {
    return (
      <WorkspaceContext.Provider value={context}>
        <Page><h1 className="k-sr-only">{i18n.t('ws.biz.models')}</h1><ModelsWindow onBack={() => {}} onClose={() => {}} /></Page>
      </WorkspaceContext.Provider>
    )
  }
  return (
    <main aria-label={i18n.t('hud.chat.transcript')}>
      <h1 className="k-sr-only">{i18n.t('hud.chat.transcript')}</h1>
      <ChatScreen backend={backend} me={TEST_PERSON} phone={phone} onClose={phone ? undefined : () => {}} onModels={() => calls.push(['OPEN', 'models'])} />
    </main>
  )
}

createRoot(document.getElementById('root')).render(
  <KalmexProvider person={TEST_PERSON} messages={kitMessages(i18n.t.bind(i18n))}>
    <Screen />
  </KalmexProvider>,
)
document.body.dataset.fixture = 'ready'
