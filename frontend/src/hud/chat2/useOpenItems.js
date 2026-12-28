import { useEffect, useMemo } from 'react'
import { requestQuit } from './requestState.js'

/** When the lines of a chat's head that still wait run out (`lines`: request -> { items }). */
export const runsOut = lines => Object.values(lines || {}).flatMap(line => line.items || [])
  .filter(item => item.status === 'waiting' && item.expires_at).map(item => item.expires_at)

/** -> what the server put under the answer ({ items, more }), or null when its answer was lost. */
export async function readDelivery(backend, cid, rid, mode) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), mode === 'dismiss' ? 1500 : 3000)
  try {
    return await backend.json(
      `/brain/v2/chats/${encodeURIComponent(cid)}/requests/${encodeURIComponent(rid)}/open-items?mode=${mode}`,
      { method: 'POST', signal: controller.signal },
    )
  } catch {
    return null                       // the chat's head, read next, says what was kept
  } finally {
    clearTimeout(timer)
  }
}

export function useOpenItems({ backend, cid, me, state, checking, refresh }) {
  const session = useMemo(() => ({ sent: new Set(), active: true }), [backend, cid, me])

  useEffect(() => {
    session.active = true
    return () => { session.active = false }
  }, [session])

  useEffect(() => {
    for (const rid of session.sent) {
      const request = state.requests[rid]
      if (!request || checking?.id === rid) continue
      if (!request.answer && !request.ack && !requestQuit(request)) continue
      session.sent.delete(rid)
      if (request.answer ? !request.answer.text : !request.ack) continue
      void readDelivery(backend, cid, rid, 'claim').then(got => {
        if (session.active && (!got || got.items?.length)) refresh()       // nothing waits elsewhere: the head stays as it is
      })
    }
  }, [backend, cid, state, checking, session, refresh])

  return { watch: rid => session.sent.add(rid) }
}
