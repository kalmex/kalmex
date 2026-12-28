// Opening one chat or one item of a chat (S14 - CHAT-TRASH-LAND-FIX, checks M2 and M3): the one answer to "can it
// be opened, and if not, what is said", for every screen that opens a single chat or a single chat item (a Result,
// its share link, a receipt). One reader of a chat's head (GET /history/threads/{cid}, read with the person's own
// rights), one reading of a chat item's 404 (the backend's one outcome, `unavailable`, backend/services/
// chat_outcome.py), and one set of words (OUTCOME_WORDS, the translation keys every screen draws an outcome with;
// components/ChatOutcome.jsx draws them). Guard: lib/chatOutcome.test.mjs finds every reader of a chat item in the
// web app from the backend's own route rules and refuses one that says it in its own words.
//
//   chatOutcome(backend, cid) ->
//     { state: 'open', head }     the chat's head (whose it is, whether it can be written, its saved count)
//     { state: 'trashed' }        in my trash: I may restore it (only the author has a trash)
//     { state: 'not_found' }      gone for me: in another person's trash, deleted for good, or never mine to read
//     { state: 'failed', error }  not known (offline, a server fault): nothing is said about the chat
//   isGone(outcome)            -> true for trashed and not_found (the chat says why it cannot be opened)
//   restoreChat(backend, cid) -> true when the chat is back (POST /chats/{cid}/restore)
//   itemOutcome(read)         -> { state: 'open', value } | { state: 'unavailable' } | { state: 'failed', error }
//                                a chat item read by its own id: one answer for everyone when it cannot be given
//   isUnavailable(error)      -> the backend's one outcome for a chat item (404)
//   TRASH_HREF                   the person's Trash (the chat list opened on its Trash)

import { readJson } from '../shell/backend/readJson.js'

export const OUTCOME_WORDS = Object.freeze({
  trashed: 'chat.outcome.trashed',
  not_found: 'chat.outcome.notFound',
  restore: 'chat.outcome.restore',
  unavailable: 'chat.outcome.unavailable',
  openTrash: 'chat.outcome.openTrash',
})

export const TRASH_HREF = '/chat?trash=1'

/** A chat, or a place in it: the message `request`. */
export const chatHref = (cid, request) => '/chat?open=' + encodeURIComponent(cid) + (request ? '&request=' + encodeURIComponent(request) : '')

export function wantsChat(search) {
  const id = new URLSearchParams(search || '').get('open')
  return /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id || '') ? id : null
}

/** The chat screen was opened on the person's Trash (TRASH_HREF): its chat list opens on the Trash. */
export function wantsTrash(search) {
  try { return new URLSearchParams(search || '').get('trash') === '1' } catch { return false }
}

/** The backend's one answer for a chat item it cannot give (backend/services/chat_outcome.py): a 404. */
export function isUnavailable(error) {
  return !!error && error.status === 404
}

/** A chat item read by its own id (`read` is the read itself, a promise): the item, or the one outcome. */
export async function itemOutcome(read) {
  try { return { state: 'open', value: await read } } catch (error) {
    return isUnavailable(error) ? { state: 'unavailable' } : { state: 'failed', error }
  }
}

/** A chat that cannot be opened and says so (trashed, or not found): not an open chat, and not a read that failed. */
export function isGone(outcome) {
  return !!outcome && (outcome.state === 'trashed' || outcome.state === 'not_found')
}

export async function chatOutcome(backend, cid, { compact = false, signal } = {}) {
  if (!cid) return { state: 'not_found' }
  try {
    const head = await readJson(backend, `/history/threads/${encodeURIComponent(cid)}${compact ? '?compact=true' : ''}`, signal)
    return head && typeof head === 'object' ? { state: 'open', head } : { state: 'failed' }
  } catch (error) {
    // the backend client throws { status } for an answer that is not ok, and no status when the request failed
    if (signal?.aborted) return { state: 'failed', error }
    if (error?.status === 403) return { state: 'not_found' }
    if (!isUnavailable(error)) return { state: 'failed', error }
  }
  try {
    const trashed = await readJson(backend, '/chats/trash', signal)
    if (Array.isArray(trashed) && trashed.some(chat => chat && chat.id === cid)) return { state: 'trashed' }
  } catch { /* the trash cannot be read: the chat is not mine to restore here */ }
  return { state: 'not_found' }
}

export async function restoreChat(backend, cid) {
  if (!cid) return false
  try {
    const response = await backend.request(`/chats/${encodeURIComponent(cid)}/restore`, { method: 'POST' })
    return response.ok
  } catch { return false }
}
