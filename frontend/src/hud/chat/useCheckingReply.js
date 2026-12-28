import { useCallback, useEffect, useRef, useState } from 'react'

const CHECKING_DELAY_MS = 1200
const CHECKING_MINIMUM_MS = 400

// Local presentation state for the most recent send. Stream state keeps advancing
// while the first words are held, so a later drop cannot start the timer again.
export function useCheckingReply() {
  const current = useRef(null)
  const [view, setView] = useState(null)

  const clear = useCallback((finishedId = null) => {
    clearTimeout(current.current?.timer)
    current.current = null
    setView(finishedId === null ? null : { id: finishedId, finished: true })
  }, [])

  useEffect(() => () => clearTimeout(current.current?.timer), [])

  const start = useCallback((id) => {
    clear()
    const reply = { id, shownAt: null, hasWords: false }
    current.current = reply
    setView({ id, visible: false })
    reply.timer = setTimeout(() => {
      reply.shownAt = performance.now()
      setView({ id, visible: true })
    }, CHECKING_DELAY_MS)
  }, [clear])

  const finish = useCallback((id, hasWords = false) => {
    const reply = current.current
    if (!reply || reply.id !== id) return
    if (hasWords && reply.hasWords) return
    const remaining = hasWords && reply.shownAt !== null
      ? reply.shownAt + CHECKING_MINIMUM_MS - performance.now()
      : 0
    if (remaining <= 0) { clear(id); return }
    reply.hasWords = true
    reply.timer = setTimeout(() => clear(id), Math.ceil(remaining))
  }, [clear])

  const activeId = useCallback(() => current.current?.id, [])
  return { pending: view?.finished ? null : view, latestId: view?.id, start, finish, clear, activeId }
}
