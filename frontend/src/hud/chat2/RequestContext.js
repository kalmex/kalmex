import { createContext, useSyncExternalStore } from 'react'

export const RequestContext = createContext(null)

const room = () => typeof window !== 'undefined' && window.matchMedia?.('(min-width: 960px) and (min-height: 560px)')
function watch(change) {
  const query = room()
  query?.addEventListener?.('change', change)
  return () => query?.removeEventListener?.('change', change)
}

export function useSideRoom() {
  return useSyncExternalStore(watch, () => room()?.matches ?? true, () => true)
}
