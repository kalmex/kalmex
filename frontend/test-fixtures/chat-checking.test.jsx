import React from 'react'
import { createRoot } from 'react-dom/client'
import { KalmexProvider } from '@kalmex/ui/react'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
// chat screen slice 1: the one chat screen on the runtime, on the computer and with `phone` (no old panel any more)
import ChatScreen from '../src/hud/chat2/ChatScreen.jsx'

const i18n = initI18n({ language: 'en' })
const query = new URLSearchParams(location.search)
const modern = true
const phone = query.get('chat') === 'phone'
const TEST_PERSON = 'p1'
const ev = (seq, type, request_id, data) => ({ seq, type, request_id, at: '2026-11-22T00:00:00Z', data })
const received = (seq, id, message) => ev(seq, 'request.received', id, {
  message, request_seq: seq, author_id: TEST_PERSON, origin: 'person', origin_ref: null,
})
const key = 'chat-checking-fixture'
const stored = JSON.parse(sessionStorage.getItem(key) || '{"requests":[],"rows":[]}')
const earlier = { id: 'earlier', role: 'user', turn_id: 'earlier', state: 'done', content: 'Earlier message' }
const readers = new Map()
let seq = 0
let current = stored.rows.at(-1)?.turn_id
let mode

const persist = () => sessionStorage.setItem(key, JSON.stringify(stored))
const result = (text) => ({ type: 'done', result: { reply: text } })
const event = (type, data) => ev(++seq, type, current, data)
const response = (status, body) => new Response(body === null ? null : JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json' },
})

function stream(id, initial = []) {
  return new Response(new ReadableStream({
    start(controller) {
      readers.set(id, controller)
      push(initial, id)
    },
    cancel() { readers.delete(id) },
  }))
}

function push(frames, id = modern ? 'modern' : current) {
  const controller = readers.get(id)
  if (frames.length) controller.enqueue(new TextEncoder().encode(frames.map(f => `data: ${JSON.stringify(f)}\n\n`).join('')))
}

const terminal = (state, failure = null) => event('request.state', { state, failure })
const complete = (text) => event('answer.committed', { kind: 'answer', text, written_by: 'conversation', work_item_id: null,
  form: null, control: null, cannot: null, notes: null, links: null, outputs: null, reply_to_seq: 1 })
const work = { work_item_id: 'lookup1', kind: 'long', title: ' ', executor: 'worker', budget_usd: null }

window.replyFixture = {
  arm(kind, delay) { mode = { kind, delay } },
  requests: () => stored.requests,
  rows: () => stored.rows,
  ready: () => modern ? readers.has('modern') : readers.has(current),
  release(kind) {
    if (modern) {
      if (kind === 'drop') push([{ type: 'drop', request_id: current, part: 'answer', attempt: 1, generation: 1, drop: true }])
      if (kind === 'error') push([terminal('failed', { plain_key: 'failed' })])
      if (kind === 'empty') push([complete(''), terminal('answered')])
      if (kind === 'stopped') push([terminal('stopped')])
    } else {
      if (kind === 'error' || kind === 'stopped') push([{ type: 'error', stopped: kind === 'stopped', can_retry: false }])
      if (kind === 'empty') push([result('')])
    }
  },
}

const backend = {
  async json(path) {
    if (path.endsWith('/availability')) return { enabled: true }
    if (path === '/history/resume?compact=true') return { thread: { id: 'checking' } }
    if (path.endsWith('/messages')) return { messages: [earlier, ...stored.rows] }
    return {}
  },
  async request(path, init = {}) {
    if (path.endsWith('/warm')) return response(204, null)
    if (path.endsWith('/stop')) {
      stored.requests.push({ path })
      persist()
      return response(202, {})
    }
    if (!init.body) {
      if (modern) return stream('modern', [
        { type: 'ready', after: 0 }, received(++seq, earlier.id, earlier.content),
        ev(++seq, 'request.state', earlier.id, { state: 'done', failure: null }),
        ...stored.rows.map(row => received(++seq, row.turn_id, row.content)),
      ])
      return stream(path.split('/').at(-2))
    }
    const body = JSON.parse(init.body)
    stored.requests.push({ path, body })
    current = body.id
    if (modern && stored.rows.some(row => row.turn_id === current)) {
      persist()
      return response(202, { request_id: current, seq, replay: true, writer: 'alive' })
    }
    stored.rows.push({ ...earlier, id: current, turn_id: current, state: 'working', content: body.message })
    persist()
    if (modern && mode?.kind === 'pre-ack-empty') {
      return new Promise(resolve => setTimeout(() => {
        resolve(response(202, { request_id: body.id, seq: seq + 1, replay: false, writer: null }))
      }, 1500))
    }
    const reply = modern ? response(202, { request_id: current, seq: seq + 1, replay: false, writer: 'started' }) : stream(current)
    if (modern) {
      push([received(++seq, current, body.message)])
      if (mode?.kind === 'stop') push([event('work.created', work), terminal('working')])
    }
    if (mode?.delay !== undefined) setTimeout(() => {
      if (mode.kind === 'action') push([event('ack.committed', { text: 'Opening your report.', reply_to_seq: 1 })])
      else {
        const frame = { type: 'text', at: 0, text: 'First words.' }
        push([modern ? { ...frame, request_id: body.id, part: 'answer', by: 'conversation', attempt: 1, generation: 1 } : frame])
      }
    }, mode.delay)
    return reply
  },
}

createRoot(document.getElementById('root')).render(
  <KalmexProvider person={TEST_PERSON} messages={kitMessages(i18n.t.bind(i18n))}>
    <ChatScreen backend={backend} me={TEST_PERSON} phone={phone} onClose={phone ? undefined : () => {}} />
  </KalmexProvider>,
)
