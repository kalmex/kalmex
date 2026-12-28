// Feature flags in the web app: the one flag client, reading GET /flags on the backend with
// the person's sign-in (authFetch). Screens use the useFlag hook (hooks/useFlag.js); docs/RELEASES.md says
// how to put a feature behind a flag.
//
// The app shell (frontend/src/shell, build S03) has its own backend client and hands it over with
// setFlagFetcher(); the old app's authFetch is then never loaded (it would bring the whole Supabase client).
import { BACKEND } from './backend'
import { createFlagClient } from './flagClient'

export { ON, OFF, COMING_SOON, stateOf } from './flagClient'

let fetcher = null

export const flagClient = createFlagClient({
  fetchFlags: async () => (fetcher
    ? fetcher('/flags', { headers: { Accept: 'application/json' } })
    : (await import('./api')).authFetch(`${BACKEND}/flags`, { headers: { Accept: 'application/json' } })),
})

// fn(path, init) -> Response: how flags are read (the shell's backend client: its token and business).
export function setFlagFetcher(fn) {
  fetcher = typeof fn === 'function' ? fn : null
  flagClient.reset()
}

// After signing out or switching the active workspace: read the flags again for the new one.
export function resetFlags() {
  flagClient.reset()
}
