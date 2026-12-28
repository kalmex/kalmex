// S10 - MODEL-SELECTOR-M2-FIX: the one chat screen (hud/chat2/ChatScreen.jsx) with three replies whose recorded routing
// names a choice that could not be used (not_allowed, no_key, not_answering), each said under its reply. The real
// screen and its stream reader; only the backend's answers are fixed here. No backend or provider call.
import React from 'react'
import { createRoot } from 'react-dom/client'
import { KalmexProvider } from '@kalmex/ui/react'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import ChatScreen from '../src/hud/chat2/ChatScreen.jsx'

const i18n = initI18n({ language: 'en' })
const query = new URLSearchParams(location.search)
const phone = query.get('chat') === 'phone'
const TEST_PERSON = 'p1'
let seq = 0
const ev = (type, request_id, data) => ({ seq: ++seq, type, request_id, at: '2026-11-28T09:00:00Z', data })
const REPLIES = [
  ['r1', 'What is two plus two?', 'Four.', { layer: 'chat', model: 'claude-haiku-5-5', reason: 'not_allowed' }],
  ['r2', 'Summarise my week', 'Three orders came in and two invoices were paid.',
    { layer: 'person', model: 'gemini-4-argon', reason: 'no_key' }],
  ['r3', 'Draft a short thank-you note', 'Thank you for your order. We are glad to have you with us.',
    { layer: 'chat', model: 'claude-fable-5-1', reason: 'not_answering' }],
]
const frames = REPLIES.flatMap(([id, message, text, dropped], i) => [
  ev('request.received', id, { message, request_seq: i + 1, author_id: TEST_PERSON, origin: 'person', origin_ref: null }),
  ev('request.outcome', id, { outcome: 'answer', basis: 'social', routing: { conversation: 'claude-sonnet-5-5@low',
    reason: 'conversation_fixed', fallback_from: null, retries: 0, tainted: false, outside: false, dropped: [dropped] } }),
  ev('answer.committed', id, { kind: 'answer', text, written_by: 'conversation', work_item_id: null, form: null,
    control: null, cannot: null, notes: null, links: null, outputs: null, reply_to_seq: i + 1 }),
  ev('request.state', id, { state: 'answered', failure: null }),
])
const response = (status, body) => new Response(body === null ? null : JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json' } })
const stream = () => new Response(new ReadableStream({
  start(controller) {
    controller.enqueue(new TextEncoder().encode([{ type: 'ready', after: 0 }, ...frames]
      .map(f => `data: ${JSON.stringify(f)}\n\n`).join('')))
  },
}))

const backend = {
  async json(path) {
    if (path.endsWith('/availability')) return { enabled: true }
    if (path === '/history/resume?compact=true') return { thread: { id: 'dropped' } }
    if (path.endsWith('/messages')) return { messages: [] }
    return {}
  },
  async request(path, init = {}) {
    if (path.endsWith('/warm')) return response(204, null)
    if (!init.body) return stream()
    return response(202, { request_id: JSON.parse(init.body).id, seq, replay: false, writer: 'started' })
  },
}

createRoot(document.getElementById('root')).render(
  <KalmexProvider person={TEST_PERSON} messages={kitMessages(i18n.t.bind(i18n))}>
    <main aria-label={i18n.t('hud.chat.transcript')}>
      <h1 className="k-sr-only">{i18n.t('hud.chat.transcript')}</h1>
      <ChatScreen backend={backend} me={TEST_PERSON} phone={phone} onClose={phone ? undefined : () => {}} />
    </main>
  </KalmexProvider>,
)
