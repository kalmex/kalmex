// The waiting message (S10.33 E3 point 4): when a message failed because no AI key could answer, and a key works now, the
// screen ASKS the server to send it. The server decides "once": it sends the newest request of that chat only when it is the
// waiting one, nothing came after it, and never twice (the same id comes out of the same waiting request, so a second tab or
// a second ask finds it already sent). The screen never builds the message itself.
import { useEffect, useRef } from 'react'
import { useAiState } from '../../shell/workspace/aiState.js'
import { labelOf, replyModel, rowOf } from '../../shell/workspace/modelChoice.js'
import { isFailed } from './requestState.js'

export const AI_FAILS = ['no_model', 'key_refused', 'provider_quota']

/** The newest request of the chat, when it is the waiting one (failed for the AI, mine); else null. */
export function waitingRequest(state, me) {
  const all = Object.entries((state && state.requests) || {}).map(([id, r]) => ({ ...r, id })).filter((r) => Number.isInteger(r.seq))
  if (!all.length) return null
  const last = all.reduce((a, b) => (b.seq > a.seq ? b : a))
  if (!isFailed(last) || !AI_FAILS.includes(last.failure && last.failure.plain_key)) return null
  if (me && last.authorId && String(last.authorId) !== String(me)) return null
  return last
}

/** The name of the model that can answer now, for the one button under a message that failed for the AI and was not sent again by
 *  itself: the model the next message runs on (GET /models), when its company's key works. Else null. Nothing is chosen here: the
 *  press sends the message again, and the server decides as for any message, so the saved choice stays what it is. */
export function readyModel(view, ai) {
  const model = replyModel(view)
  const company = model && rowOf(view, model)?.provider
  return company && (ai?.providers || []).some((p) => p.provider === company && ['works', 'not_tried'].includes(p.state)) ? labelOf(view, model) : null
}

export function useResumeWaiting({ backend, workspaceId, cid, state, me }) {
  const ai = useAiState(backend, workspaceId)
  const asked = useRef(new Set())
  const waiting = waitingRequest(state, me)
  const working = ai && ai.state === 'works'
  useEffect(() => {
    if (!working || !cid || !waiting || asked.current.has(waiting.id)) return
    asked.current.add(waiting.id)
    backend.request(`/brain/v2/chats/${encodeURIComponent(cid)}/requests/${encodeURIComponent(waiting.id)}/resume`, { method: 'POST' }).catch(() => {})
  }, [working, cid, waiting && waiting.id, backend])
  return ai
}
