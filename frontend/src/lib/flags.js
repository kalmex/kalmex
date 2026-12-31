// Feature flags in the web app: the one flag client, reading GET /flags on the backend. Screens use the
// useFlag hook (hooks/useFlag.js).
// The app hands over how a path is read with setFlagFetcher() (App.jsx: the shell's backend client, with the
// person's token and business); until then every flag is off.
import { createFlagClient } from './flagClient'

export { ON, COMING_SOON, stateOf } from './flagClient'

let fetcher = null

export const flagClient = createFlagClient({
  fetchFlags: () => fetcher('/flags', { headers: { Accept: 'application/json' } }),
})

// fn(path, init) -> Response
export function setFlagFetcher(fn) {
  fetcher = typeof fn === 'function' ? fn : null
  flagClient.reset()
}
