// The text conversation publishes its activity for the HUD.
import { useSyncExternalStore } from 'react'

const IDLE = Object.freeze({ state: 'idle' })
const THINKING = Object.freeze({ state: 'thinking' })

let current = IDLE
const listeners = new Set()

export function getActivity() { return current }

/** Change what the HUD shows. Unknown states fall back to idle. */
export function setActivity(patch) {
  current = patch.state === 'thinking' ? THINKING : IDLE
  for (const fn of listeners) fn()
}

export function resetActivity() { setActivity({ ...IDLE }) }

export function subscribeActivity(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export function useActivity() {
  return useSyncExternalStore(subscribeActivity, getActivity, getActivity)
}

export function pillState({ state }, chatOpen) {
  if (state === 'thinking' && !chatOpen) return 'THINKING'
  return null
}
