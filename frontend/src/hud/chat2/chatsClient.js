// The chat list and the chat's name for the one chat screen (chat screen slice 1, DESIGN 4.1): the person's chats
// (S13's history list), the chat to open first, a chat's head (whose it is, whether it is shared), its name, and a new
// chat on the runtime. No reply path: the chat's words come only from the runtime's stream (useChatRuntime.js).
//
//   resume()                  GET  /history/resume           -> the chat to open first, or null
//   threads({scope, offset})  GET  /history/threads          -> { threads, next_offset }
//   name(cid, title)          PATCH /chats/{cid}/title       -> { ok, title } | { ok: false, error: 'not_yours' | 'failed' }
//   create()                  POST /brain/v2/chats           -> the new chat's id
//   trashedChats()            GET  /chats/trash              -> the person's chats in the trash ({ id, title, days_left })
//   chatAction(op, cid)       DELETE /chats/{cid} (trash), POST /chats/{cid}/restore, DELETE /chats/{cid}/erase
//                                                            -> { ok } | { ok: false, error: the route's detail }
// The chat's head and why a chat cannot be opened come from lib/chatOutcome.js, the one reader for every screen.
import { readJson } from '../../shell/backend/readJson.js'

export function createChatsClient({ backend }) {
  return {
    async resume(signal) {
      const got = await readJson(backend, '/history/resume?compact=true', signal)
      return got?.thread?.id ? got.thread : null
    },
    threads({ scope = 'all', offset = 0 } = {}, signal) {
      return readJson(backend, `/history/threads?scope=${encodeURIComponent(scope)}&offset=${offset}&limit=20`, signal)
    },
    async name(cid, title) {
      if (!cid) return { ok: false, error: 'failed' }
      try {
        const response = await backend.request(`/chats/${encodeURIComponent(cid)}/title`, { method: 'PATCH',
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: String(title || '').trim() }) })
        const body = await response.json().catch(() => ({}))
        if (response.ok) return { ok: true, title: body.title }
        return { ok: false, error: response.status === 403 ? 'not_yours' : 'failed' }
      } catch { return { ok: false, error: 'failed' } }
    },
    async create() {
      const got = await backend.json('/brain/v2/chats', { method: 'POST' })
      if (!got || typeof got.conversation_id !== 'string') throw new Error('no chat id')
      return got.conversation_id
    },
    trashedChats(signal) {
      return readJson(backend, '/chats/trash', signal)
    },
    async chatAction(operation, cid) {
      if (!cid || !['trash', 'restore', 'erase'].includes(operation)) return { ok: false, error: 'failed' }
      const suffix = operation === 'trash' ? '' : `/${operation}`
      const method = operation === 'restore' ? 'POST' : 'DELETE'
      try {
        const response = await backend.request(`/chats/${encodeURIComponent(cid)}${suffix}`, { method })
        const body = await response.json().catch(() => ({}))
        return response.ok ? { ok: true } : { ok: false, error: body.detail }
      } catch { return { ok: false, error: 'failed' } }
    },
  }
}
