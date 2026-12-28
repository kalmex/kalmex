import { ev, received } from '../src/hud/chat2/eventFakes.mjs'

const response = (status, body) => new Response(body === null ? null : JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json' } })
const never = () => new Promise(() => {})

/** The backend of one case: its stream (ready, then the case's frames; it stays open), its saved results, and a send
 *  that is accepted, or never answered (`hang`). */
// a drawn 320 x 200 picture (sky, grass, a house), so a thumbnail and the opened picture are plainly a picture
const PNG = Uint8Array.from(atob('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'), c => c.charCodeAt(0))

export function backendOf({ frames, setup = {} }, onReady = () => {}) {
  const results = setup.results || {}
  const deliveries = { ...setup.deliveries }
  let stream
  const stored = [...(setup.pictures || [])]
  let lastSeq = frames.at(-1)?.seq || 0
  return {
    async json(path, init = {}) {
      if (setup.openItems && path.startsWith('/history/threads/')) {
        const id = path.split('/')[3].split('?')[0]
        return { id, title: id, can_write: true, open_items: id === 'c1' ? { ...deliveries } : {} }
      }
      if (setup.fact && path.startsWith('/history/threads/')) {
        return { id: 'c1', can_write: true, marks: setup.marks }
      }
      if (path.includes('/state?proof=')) return { sources: setup.sources || [] }
      if (path.includes('/open-items?')) {
        if (setup.reminderFailure) throw new Error('Fixture reminder read failed')
        if (setup.reminderSlow) {
          await new Promise((resolve, reject) => init.signal.addEventListener('abort', reject, { once: true }))
        }
        const request = path.split('/').at(-2)
        deliveries[request] = { ...setup.openItems, items: setup.openItems.items.map(item => ({
          status: 'waiting', ...item, dismissed_at: path.endsWith('dismiss') ? new Date().toISOString() : null,
        })) }
        return setup.openItems
      }
      if (setup.task && path.startsWith('/tasks/')) {          // a task a chat made, and its place in the calendar (setup.calendar)
        (globalThis.__taskCalls ||= []).push([init.method || 'GET', path])
        if (path.startsWith('/tasks/calendar?')) return { state: setup.calendar, taken: {} }
        if (path.endsWith('/calendar')) return { state: setup.calendar === 'connect' ? 'connect' : 'on', at: { day: setup.task.due_date, time: setup.task.due_time }, link: null }
        return { task: setup.task }
      }
      if (path === '/history/resume?compact=true') return { thread: { id: 'c1' } }
      if (path === '/brain/v2/sites') return setup.sites || {}
      if (path.endsWith('/reconnect')) return { authorize_url: '/chat-exchange-provider-test' }
      const rid = path.match(/^\/history\/results\/([^/?]+)$/)?.[1]
      if (rid) {
        if (results[rid]) return results[rid]
        throw Object.assign(new Error('not found'), { status: 404 })
      }
      if (/\/history\/results\/[^/]+\/share$/.test(path)) return { id: path.split('/')[3], shared: true }
      if (path.endsWith('/availability')) return { enabled: true }
      if (path.endsWith('/messages')) return { messages: [] }
      return {}
    },
    async request(path, init = {}) {
      if (setup.fact && path === '/facts/' + setup.fact.id + '?preview=true') return response(200, setup.preview)
      if (setup.fact && path === '/facts/' + setup.fact.id) return response(200, setup.fact)
      if (setup.fact && path === '/facts/' + setup.fact.id + '/erase') {
        setup.marks = setup.marks.map(m => ({ ...m, kind: 'erased', fact_id: null, at: setup.erasedAt }))
        return response(200, { forgotten: 1 })
      }
      if (setup.fact && path === '/facts/' + setup.fact.id + '/restore') {
        setup.marks = []
        return response(200, { status: 'active' })
      }
      if (path.endsWith('/warm')) return response(204, null)
      if (path.includes('/stream')) {
        const visible = setup.sourcesByChat?.[path.split('/')[4]] ?? (setup.history && !path.includes('/' + setup.history + '/') ? [] : frames)
        const lines = [{ type: 'ready', after: 0 }, ...visible].map(f => `data: ${JSON.stringify(f)}\n\n`).join('')
        return new Response(new ReadableStream({
          start(controller) {
            stream = controller
            controller.enqueue(new TextEncoder().encode(lines))
            if (setup.liveFrames) window.__pushChatFrames = batch => {
              stream.enqueue(new TextEncoder().encode(batch.map(f => `data: ${JSON.stringify(f)}\n\n`).join('')))
            }
          },
          // The chat consumed the chunk with its ready frame. Ignore streams from an unmounted case.
          pull() { onReady() },
        }), { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
      }
      if (/^\/models(\?|$)/.test(path) && !init.method) return response(200, setup.modelView || { kinds: [], models: [], providers: [] })
      if (/^\/customers\?/.test(path)) {
        const q = new URLSearchParams(path.split('?')[1]).get('q').toLowerCase()
        return setup.customers ? response(200, { customers: setup.customers.filter(c => c.name.toLowerCase().includes(q)), more: false }) : response(503, {})
      }
      if (/^\/brain\/v2\/people\?/.test(path)) {
        const q = new URLSearchParams(path.split('?')[1]).get('q').toLowerCase()
        return setup.people ? response(200, { mailboxes: setup.mailboxes || [], people: setup.people.filter(p => (p.name + p.email).toLowerCase().includes(q)) }) : response(503, {})
      }
      if (/^\/brain\/v2\/places\?/.test(path)) {
        const asked = new URLSearchParams(path.split('?')[1])
        window.__places_asked = [...(window.__places_asked || []), asked.get('q') + ' ' + asked.get('lang')]
        return setup.known ? response(200, { options: setup.known[asked.get('q')] || [] }) : response(503, {})
      }
      // the steps of an answer or a job; without any the server has nothing under this address (backend/services/mind/flow.py)
      if (path.endsWith('/flow')) {
        if (setup.flows === 'broken') return response(500, {})
        const flow = setup.flows?.[path.split('/').at(-2)]
        return flow ? response(200, flow) : response(404, { code: 'unavailable' })
      }
      if (path.endsWith('/charge')) return response(200, { recorded: false })
      if (path.includes('/stop') || (!setup.many && path.includes('/decide'))) return response(200, { ok: true })
      // the pictures of the chat: an upload is kept with no message until a request names it
      const pic = path.match(/^\/brain\/v2\/chats\/[^/]+\/pictures(?:\/([^/?]+))?(\?.*)?$/)
      if (pic) {
        if (init.method === 'POST') {
          if (setup.pictureSlow) {          // the upload stays open until the page releases it, or the person takes it out
            await new Promise((resolve, reject) => {
              window.__releaseUpload = resolve
              init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')), { once: true })
            })
          }
          if (setup.pictureRefusal) return response(setup.pictureRefusal.status, { code: setup.pictureRefusal.code })
          const query = new URLSearchParams(pic[2] || '')
          const pdf = init.body?.type === 'application/pdf' && setup.pdf
          if (pdf?.confirm && !query.has('confirmed')) return response(202, { confirm: true, page_count: pdf.page_count })
          const row = { id: `p${stored.length + 1}`, name: query.get('name'), mime: init.body?.type || 'image/png', request_ids: [],
            ...(init.body?.type?.startsWith('text/') ? { size: init.body.size } : {}),
            ...(pdf ? { page_count: pdf.page_count, thumbnail: pdf.thumbnail } : {}) }
          stored.push(row)
          return response(201, row)
        }
        if (init.method === 'DELETE') { stored.splice(stored.findIndex(r => r.id === pic[1]), 1); return response(204, null) }
        if (pic[1]) return new Response(PNG, { status: 200, headers: { 'Content-Type': 'image/png' } })
        return response(200, stored)
      }
      // a written mail as the server holds it: what was kept of the person's own words, else as the test gives it
      const draft = path.match(/^\/brain\/v2\/chats\/[^/]+\/drafts\/([^/?]+)$/)
      if (draft) return window.__drafts?.[draft[1]] || setup.stored ? response(200, window.__drafts?.[draft[1]] || setup.stored) : response(404, {})
      if (!init.body) return response(200, {})
      if (setup.many && init.method === 'POST') {
        const body = JSON.parse(init.body)
        window.__posts = [...(window.__posts || []), { path, body }]
        if (setup.jobRefused && path.endsWith('/job')) return response(503, {})
        if (path.endsWith('/ask') && body.do === 'keep') {
          window.__drafts = { ...window.__drafts, [path.split('/').at(-2)]: { subject: 'Good day', from: 'info@example.org', to: 'dana@example.org', files: [], before: '', ...body, ...(body.sender ? { from: body.sender } : {}) } }
          return response(200, { kept: 2 })
        }
        if (setup.noMailbox && path.endsWith('/ask')) return response(422, { detail: 'no_mailbox', code: 'no_mailbox', message: 'No Gmail is connected for sending.' })
        const match = path.match(/^\/brain\/v2\/actions\/([^/]+)\/(change|decide|undo)$/)
        if (match) {
          const card = frames.find(f => f.data?.action_id === match[1])
          if (!card) return response(404, {})
          const data = card.data
          if (match[2] === 'change') data.fields.find(f => f.key === body.key).value = body.value
          else if (match[2] === 'undo') Object.assign(data, { undo: false, undone: true, result: { text: 'Taken back by you at 10:07. It is as it was before.', link: null } })
          else {
            data.undo = body.decision === 'approve' && data.tool === 'create_task'
            data.state = body.decision === 'reject' ? 'rejected' : 'done'
            data.result = data.state === 'done' ? { text: null, link: 'https://example.org/' + data.action_id } : null
          }
          window.__pushChatFrames([{ ...card, seq: ++lastSeq, type: 'action.changed' }])
          return response(200, body.always ? { always_saved: true } : {})
        }
      }
      const body = JSON.parse(init.body)
      if (path.endsWith('/requests')) window.__sent = [...(window.__sent || []), body]
      if (setup.hang) return never()
      for (const id of body.pictures || []) stored.find(r => r.id === id)?.request_ids.push(body.id)
      if (body.regenerate) window.__regenerations = [...(window.__regenerations || []), body.regenerate]
      if (body.confirmation) window.__confirmation = body.confirmation
      if (body.pictures) window.__attachedMessage = body.message
      if (body.pictures) window.__picturesSent = [...(window.__picturesSent || []), body.pictures]
      if (setup.replyOnSend && path.endsWith('/requests')) {
        const at = ++lastSeq
        const text = setup.replyOnSend
        const reply = [
          received(at, body.id, body.message),
          ...(setup.many && body.ask_reply ? [ev(++lastSeq, 'form.answered', body.ask_reply.question, {
            form_request_id: body.ask_reply.question, by_request_id: body.id,
          })] : []),
          ev(++lastSeq, 'answer.committed', body.id, { kind: 'answer', text, reply_to_seq: at, ...(setup.replyNotes ? { notes: setup.replyNotes } : {}) }),
          ev(++lastSeq, 'request.state', body.id, { state: 'answered' }),
        ]
        stream.enqueue(new TextEncoder().encode(reply.map(frame => `data: ${JSON.stringify(frame)}\n\n`).join('')))
        return response(202, { request_id: body.id, seq: at, replay: false, writer: 'started' })
      }
      return response(202, { request_id: body.id, seq: 1, replay: false, writer: 'started' })
    },
  }
}
