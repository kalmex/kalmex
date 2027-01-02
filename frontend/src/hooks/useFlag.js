// useFlag: is a switch of this installation on?
//
//   const recovery = useFlag('soft_delete')
//   if (recovery.on) return <Recovery />
//
// { on, ready, unavailable, retry }. Off until the backend has answered, and off when it cannot. One request serves every screen;
// the answer is kept for a minute, read again when the tab comes back, and read at once when the person switches business
// (lib/workspace.js).
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { flagClient, isOn } from '../lib/flags'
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
  const retry = useCallback(() => flagClient.load({ force: true, scope: loadedScope }), [loadedScope])
  return { on: isOn(flags, key), ready, unavailable: ready && !ok, retry }
}
