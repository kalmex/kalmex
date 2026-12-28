// The chat history API (feature 3.1, backend/routers/history.py), for the history screen and the HUD
// chat mode. It talks through the shell's backend client (shell/backend/backendClient.js, build
// S03): every call carries the person's token from the shell's sign-in client and the open business,
// and the backend answers with what the database row rules allow: the person's own chats and results,
// and the ones shared with the business.
//
//   const api = createHistoryApi(backend)       // backend: { json(path, init), request(path, init) }
function query(params) {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params || {})) if (v !== undefined && v !== null && v !== '') q.set(k, String(v))
  const s = q.toString()
  return s ? `?${s}` : ''
}

import { visitResult } from '../components/history/useResultVisit.js'
import { readJson } from '../shell/backend/readJson.js'
import { chatOutcome, itemOutcome, restoreChat } from './chatOutcome.js'

const post = body => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export function createHistoryApi(backend) {
  if (!backend || typeof backend.json !== 'function' || typeof backend.request !== 'function') {
    throw new Error('createHistoryApi needs the shell backend client')
  }
  const read = (path, signal) => readJson(backend, `/history${path}`, signal)
  const json = (path, init) => backend.json(`/history${path}`, init)
  const id = value => encodeURIComponent(value)
  return {
    sources: (chat, request, signal) => backend.json(`/brain/v2/chats/${id(chat)}/state${query({ proof: request })}`, { signal }),
    // what the work of this message had found when it ended without its result
    found: (chat, request, signal) => backend.json(`/brain/v2/chats/${id(chat)}/state${query({ found: request })}`, { signal }),
    listThreads: ({ scope = 'all', offset = 0, limit = 20 } = {}, signal) => read(`/threads${query({ scope, offset, limit })}`, signal),
    resume: signal => read('/resume', signal),
    // opening one chat: its head, or why it cannot be opened (lib/chatOutcome.js, the one reader for every screen)
    outcome: (thread, signal) => chatOutcome(backend, thread, { signal }),
    restore: thread => restoreChat(backend, thread),
    // one page of a thread: the newest page without `before`, an older one with the cursor of the page
    // before it (`next_before`)
    messagesPage: (thread, before = null, limit = 25, signal) => read(`/threads/${id(thread)}/messages${query({ before, limit })}`, signal),
    threadResults: (thread, signal) => read(`/threads/${id(thread)}/results`, signal),
    shareThread: (thread, shared) => json(`/threads/${id(thread)}/share`, post({ shared: !!shared })),
    listResults: ({ scope = 'all', offset = 0, limit = 20 } = {}, signal) => read(`/results${query({ scope, offset, limit })}`, signal),
    // reopen a saved result: what was delivered when the work finished; no model is called. The one reader of a
    // Result by its id (a chat item: lib/chatOutcome.js itemOutcome): { state: 'open', value } or the one outcome
    visitResult: work => visitResult(backend, work),
    openResult: (result, signal) => itemOutcome(read(`/results/${id(result)}`, signal)),
    shareResult: (result, shared) => json(`/results/${id(result)}/share`, post({ shared: !!shared })),
    // no retry here: History is read only; a reply that did not finish is retried in the chat itself, on the runtime
    // (chat screen slice 1 fix, B1: the old retry route is on slice 3's deletion list)
  }
}
