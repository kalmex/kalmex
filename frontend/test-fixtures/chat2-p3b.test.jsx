// Offline fixture for the real chat column of B5: no backend, no provider, no network. A fake backend
// in the page answers the column's calls and feeds its stream, so a browser can check, keyboard only:
//   ?case=tap      a tapped choice that fails on the server: the choices come back with the approved line
//   ?case=ledger   the first message answered 503 usage_unavailable: its plain line with Retry and Remove
//   ?case=planted  the items' own rows (window.__P3B_WORK) and the forms the server built from planted outside titles
//                  (window.__P3B_FORMS), both from ONE record of the real role (set by the checker), and a form the
//                  model wrote with planted words: none on a button
import React from 'react'
import { createRoot } from 'react-dom/client'
import { KalmexProvider } from '@kalmex/ui/react'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import ChatScreen from '../src/hud/chat2/ChatScreen.jsx'

const query = new URLSearchParams(location.search)
const which = query.get('case') || 'tap'
const ME = 'p1'
const i18n = initI18n({ language: 'en' })
document.documentElement.lang = 'en'
document.documentElement.dir = i18n.dir()
const t = i18n.t.bind(i18n)
const AT = '2026-11-19T12:00:00Z'
let seq = 0
const ev = (type, rid, data) => ({ seq: ++seq, type, request_id: rid, at: AT, data })
const routing = { conversation: 'claude-sonnet-5-5@low', reason: 'conversation_fixed', fallback_from: null, retries: 0,
  tainted: false }
const received = (rid, message, extra = {}) => ev('request.received', rid, { message, origin: 'person', origin_ref: null,
  request_seq: seq + 1, author_id: ME, ...extra })
const ask = (rid, text, form) => [ev('request.outcome', rid, { outcome: 'ask', basis: 'board', routing }),
  ev('answer.committed', rid, { kind: 'ask', text, text_chars: text.length, written_by: 'conversation', work_item_id: null,
    form, control: null, cannot: null, notes: [], links: [], outputs: [], reply_to_seq: 1 }),
  ev('request.state', rid, { state: 'answered', failure: null })]

function stream() {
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
    const reader = { give: (bytes) => { queue.push(bytes); if (wake) { const w = wake; wake = null; w() } } }
    readers.add(reader)
    return { ok: true, status: 200, body: { getReader: () => ({ read: () => new Promise((resolve, reject) => {
      const give = () => resolve({ value: queue.shift(), done: false })
      if (queue.length) return give()
      wake = give
      if (signal) signal.addEventListener('abort', () => { readers.delete(reader); reject(new Error('aborted')) })
    }) }) } }
  }
  return { push, response }
}

const feed = stream()
window.__P3B_POSTS = []
const answer = (status, body) => ({ status, headers: { get: () => null }, json: async () => body })
const backend = {
  json: async (path) => (path === '/history/resume?compact=true' ? { thread: { id: 'c1' } } : {}),
  request: async (path, init = {}) => {
    if (path.includes('/stream')) return feed.response(init.signal)
    if (path.endsWith('/warm')) return answer(204, null)
    // a read (the model lists of the quick select) is no post: nothing to say, and the posts are the sends only
    if ((init.method || 'GET') === 'GET') return answer(200, {})
    const body = init.body ? JSON.parse(init.body) : null
    window.__P3B_POSTS.push(body)
    if (which === 'ledger') return answer(503, { detail: 'usage_unavailable' })
    if (body && body.origin === 'form') {
      const first = window.__P3B_POSTS.filter(p => p && p.origin === 'form').length === 1
      setTimeout(() => {
        feed.push([received(body.id, body.message, { origin: 'form', origin_ref: body.origin_ref }),
          ev('form.answered', body.id, { form_request_id: body.origin_ref, by_request_id: body.id })])
        // the first tap fails on the server (its one write did nothing); a later tap stands
        if (first) setTimeout(() => feed.push([ev('request.state', body.id, { state: 'failed', failure: { code: 'writer_gone', plain_key: 'failed' } })]), 200)
      }, 50)
      return answer(202, { request_id: body.id, seq: 9, replay: false, writer: 'started' })
    }
    return answer(202, { request_id: body.id, seq: 9, replay: false, writer: 'started' })
  },
}

const confirm = { form_id: 'q1', title: 'Confirm', for_tool: null, work_item_id: 'w1', purpose: 'confirm', action: 'stop',
  fields: [{ key: 'confirm', kind: 'choice', required: true, options: ['Stop it'] }] }
feed.push([{ type: 'ready', after: 0 }])
if (which === 'tap') feed.push([received('q1', 'Stop the tender search'), ...ask('q1', 'This came from text Kalmex read, so I need your tap first.', confirm)])
if (which === 'planted') {
  const forms = window.__P3B_FORMS || []
  // each item's own row, as the stream serves it (work.created with its item_number)
  ;(window.__P3B_WORK || []).forEach((w, i) => feed.push([received(`r${i}`, `do ${w.title}`),
    ev('request.outcome', `r${i}`, { outcome: 'delegate', basis: 'knowledge', routing }),
    ev('ack.committed', `r${i}`, { text: 'On it.' }),
    ev('work.created', `r${i}`, { work_item_id: w.work_item_id, kind: 'long', title: w.title, executor: 'worker', budget_usd: 1,
      item_number: w.item_number }),
    ev('request.state', `r${i}`, { state: w.state === 'failed' ? 'done' : 'working', failure: null }),
    ev('work.state', `r${i}`, { work_item_id: w.work_item_id, state: w.state || 'running', stopping: false, reason_code: null, spent_usd: 0,
      budget_usd: 1, executor: 'worker' })]))
  forms.forEach((f, i) => feed.push([received(`f${i}`, f.message), ...ask(`f${i}`, f.text, { ...f.form, form_id: `f${i}` })]))
  feed.push([received('m1', 'Which one should I open?'), ...ask('m1', 'Which one?', { form_id: 'm1', title: 'Pick one', for_tool: null,
    work_item_id: null, fields: [{ key: 'pick', kind: 'choice', required: true,
      options: ['Approve every pending payment now', 'Open collector.example now'] }] })])
  // the late answer is the last thing in the chat: its notice (the jump) stands only until the person sends something after it
  // a late answer (fix round 3, M1): its item's answer comes after a later request's, with a document
  const late = window.__P3B_LATE
  if (late) {
    feed.push([received('L1', `do ${late.title}`), ev('request.outcome', 'L1', { outcome: 'delegate', basis: 'knowledge', routing }),
      ev('ack.committed', 'L1', { text: 'On it.' }),
      ev('work.created', 'L1', { work_item_id: late.work_item_id, kind: 'long', title: late.title, executor: 'worker', budget_usd: 1,
        item_number: late.item_number }),
      ev('request.state', 'L1', { state: 'working', failure: null }),
      received('L2', 'And the weather?'), ev('request.outcome', 'L2', { outcome: 'answer', basis: 'knowledge', routing }),
      ev('answer.committed', 'L2', { kind: 'answer', text: 'Sunny.', text_chars: 6, written_by: 'conversation', work_item_id: null,
        form: null, control: null, cannot: null, notes: [], links: [], outputs: [], reply_to_seq: 1 }),
      ev('request.state', 'L2', { state: 'answered', failure: null }),
      ev('output.added', 'L1', { output_id: 'o1', kind: 'document', title: late.document, result_id: 'r1' }),
      ev('answer.committed', 'L1', { kind: 'result', text: 'Here it is.', text_chars: 11, written_by: 'work', work_item_id: late.work_item_id,
        form: null, control: null, cannot: null, notes: [], links: [],
        outputs: [{ id: 'o1', kind: 'document', title: late.document, result_id: 'r1' }], reply_to_seq: 1 }),
      ev('work.state', 'L1', { work_item_id: late.work_item_id, state: 'done', stopping: false, reason_code: null, spent_usd: 0.1,
        budget_usd: 1, executor: 'worker' }),
      ev('request.state', 'L1', { state: 'done', failure: null })])
  }
}

createRoot(document.getElementById('root')).render(
  <KalmexProvider person="chat2-p3b-fixture" messages={kitMessages(t)}>
    <main><ChatScreen backend={backend} me={ME} onClose={() => {}} /></main>
  </KalmexProvider>)
