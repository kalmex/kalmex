import { useEffect, useRef } from 'react'

// Lists stay mounted to keep their scroll position. Cancel reads when hidden too.
export function useReadSignal(active = true) {
  const signal = useRef(null)
  useEffect(() => {
    const controller = new AbortController()
    signal.current = controller.signal
    if (!active) controller.abort()
    return () => controller.abort()
  }, [active])
  return signal
}
