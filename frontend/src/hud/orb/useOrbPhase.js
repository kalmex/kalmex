import { useEffect, useState } from 'react'
import { useChatSignal } from './chatSignal.js'
import { orbPhase } from './orbPhase.js'
export function useOrbPhase(activity) {
  const chat = useChatSignal()
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    setNow(Date.now())
    if (!chat.finishedAt) return undefined
    const timer = setTimeout(() => setNow(Date.now()), Math.max(0, chat.finishedAt + 2400 - Date.now()))
    return () => clearTimeout(timer)
  }, [chat.finishedAt])
  return orbPhase({ activity, chat, now: Math.max(now, Date.now()) })
}
