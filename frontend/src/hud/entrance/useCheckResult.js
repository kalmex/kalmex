import { useCallback, useEffect, useRef, useState } from 'react'
import { entranceArmed, entranceCheckDue, finishEntrance, finishEntranceCheck, readEntranceCheck, saveEntranceCheck } from './entrance.js'
import { loadSystemCheck, shouldOpenSystemCheck } from './systemCheck.js'

/** `people`: the open window's name, `open`: opens one by its name. */
export function useCheckResult({ ready, backend, personId, workspaceId, people, open, notify }) {
  const [check, setCheck] = useState(null)
  const notice = useRef(notify)
  notice.current = notify
  const manual = useRef(false)
  const generation = useRef(0)
  useEffect(() => {
    manual.current = people === 'system-check'
    if (!manual.current) return
    generation.current += 1
    finishEntranceCheck()
  }, [people])
  const current = check?.personId === personId && check?.workspaceId === workspaceId ? check : null

  useEffect(() => {
    if (!ready || !personId || !workspaceId) return
    let controller
    const start = () => {
      controller?.abort()
      controller = new AbortController()
      const { signal } = controller
      const version = generation.current
      const manualAtStart = manual.current
      loadSystemCheck(backend, { signal }).then(rows => {
        if (signal.aborted) return
        finishEntrance()
        if (manual.current || manualAtStart || version !== generation.current) return
        if (shouldOpenSystemCheck(rows)) {
          if (!entranceCheckDue()) return
          const recorded = { personId, workspaceId, rows }
          saveEntranceCheck(recorded)
          setCheck(recorded)
        } else {
          saveEntranceCheck(null)
          setCheck(old => old?.shown ? old : null)
          notice.current?.(rows)
        }
      })
    }
    const pending = readEntranceCheck()
    if (pending?.personId === personId && pending.workspaceId === workspaceId &&
        Array.isArray(pending.rows) && shouldOpenSystemCheck(pending.rows)) {
      setCheck(pending)
    } else if (entranceArmed()) start()
    globalThis.addEventListener?.('kalmex-ai-changed', start)
    return () => {
      globalThis.removeEventListener?.('kalmex-ai-changed', start)
      controller?.abort()
    }
  }, [ready, backend, personId, workspaceId])

  useEffect(() => {
    if (!ready || people || !current || current.shown) return
    open('system-check-auto')
  }, [ready, people, current, open])

  const onShown = useCallback(() => {
    if (!current || current.shown) return
    finishEntranceCheck()
    setCheck({ ...current, shown: true })
  }, [current])

  return current ? { rows: current.rows, onShown } : undefined
}
