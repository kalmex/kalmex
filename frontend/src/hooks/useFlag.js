// useFlag: is a feature on for the active workspace?
//
//   const inbox = useFlag('new_inbox')
//   if (inbox.on) return <NewInbox />
//   if (inbox.comingSoon) return <OldInbox note="The new inbox is coming soon" />
//   return <OldInbox />
//
// { state: 'on' | 'off' | 'coming_soon', on, comingSoon, ready }. Off until the backend has answered, and
// off when it cannot (a feature behind a flag falls back to its old self, never to an error). One request
// serves every screen; the answer is kept for a minute, read again when the tab comes back, and read at
// once for the new business when the person switches business (lib/workspace.js).
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { flagClient, stateOf, ON, COMING_SOON } from '../lib/flags'
import { getWorkspaceId, subscribeWorkspace } from '../lib/workspace'

function useFlagClient(explicitScope) {
  const workspace = useSyncExternalStore(subscribeWorkspace, getWorkspaceId, getWorkspaceId)
  const scope = explicitScope || workspace || 'no-workspace'
  const snapshot = useSyncExternalStore(flagClient.subscribe, flagClient.snapshot, flagClient.snapshot)
  useEffect(() => {
    flagClient.load({ scope })
    const again = () => { if (document.visibilityState === 'visible') flagClient.load({ scope }) }
    document.addEventListener('visibilitychange', again)
    return () => document.removeEventListener('visibilitychange', again)
  }, [scope])
  return snapshot
}

// scope: whose flags; by default the active workspace (a new one reads them again at once).
export function useFlag(key, { scope } = {}) {
  const { flags, ready, ok, scope: loadedScope } = useFlagClient(scope)
  const state = stateOf(flags, key)
  const retry = useCallback(() => flagClient.load({ force: true, scope: loadedScope }), [loadedScope])
  return { state, on: state === ON, comingSoon: state === COMING_SOON, ready, unavailable: ready && !ok, retry }
}

// Every flag that is on or coming soon: { key: state }.
export function useFlags({ scope } = {}) {
  return useFlagClient(scope).flags
}
