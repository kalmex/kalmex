// Feature flags in the web app: the pure part, no React, no Supabase, unit tested on its own
// (flagClient.test.mjs). flags.js wires it to the backend; screens use the useFlag hook.
//
// The backend decides every flag for the active workspace (GET /flags -> {"flags": {"<key>": "on" |
// "coming_soon"}}; a flag not listed is off). This client keeps the answer for a minute, shares one request
// between every screen that asks at the same moment, and fails safe: no answer, a broken answer or a
// signed-out person means every flag is off, so a screen behind a flag shows its old self, never an error.

export const ON = 'on'
export const OFF = 'off'
export const COMING_SOON = 'coming_soon'
export const TTL_MS = 60_000
const KEY = /^[a-z][a-z0-9_]{1,62}$/

// {"flags": {...}} -> {key: 'on' | 'coming_soon'}; anything else is dropped (off).
export function parseFlags(json) {
  const out = {}
  const flags = json && typeof json === 'object' ? json.flags : null
  if (!flags || typeof flags !== 'object' || Array.isArray(flags)) return out
  for (const [key, state] of Object.entries(flags)) {
    if (KEY.test(key) && (state === ON || state === COMING_SOON)) out[key] = state
  }
  return out
}

export function stateOf(flags, key) {
  const s = flags && Object.prototype.hasOwnProperty.call(flags, key) ? flags[key] : OFF
  return s === ON || s === COMING_SOON ? s : OFF
}

// One client per app. fetchFlags() -> a fetch Response (or throws); scope names whose flags these are (the
// signed-in person and the active workspace): a new scope reads the flags again at once.
export function createFlagClient({ fetchFlags, ttl = TTL_MS, now = () => Date.now() }) {
  let state = { flags: Object.freeze({}), at: 0, scope: null, ready: false, ok: false }
  let inflight = null
  let inflightScope = null
  const listeners = new Set()

  function publish(next) {
    state = next
    for (const fn of [...listeners]) {
      try { fn() } catch { /* a listener never breaks the others */ }
    }
  }

  async function fetchOnce(scope) {
    try {
      const res = await fetchFlags()
      if (!res || !res.ok) throw new Error(`flags answered ${res ? res.status : 'nothing'}`)
      const flags = Object.freeze(parseFlags(await res.json()))
      // an answer for a scope that is no longer current (signed out, switched workspace) is dropped
      if (state.scope === scope) publish({ flags, at: now(), scope, ready: true, ok: true })
    } catch {
      // fail safe: keep what this scope already had (stale beats nothing), otherwise everything is off
      if (state.scope === scope) publish({ flags: state.flags, at: now(), scope, ready: true, ok: false })
    }
    return state.scope === scope ? state.flags : Object.freeze({})
  }

  return {
    // Read the flags if the copy is older than the TTL (or force), sharing a running request.
    load({ force = false, scope = 'default' } = {}) {
      const fresh = state.scope === scope && state.ready && now() - state.at < ttl
      if (!force && fresh) return Promise.resolve(state.flags)
      if (inflight && inflightScope === scope) return inflight
      if (state.scope !== scope) publish({ flags: Object.freeze({}), at: 0, scope, ready: false, ok: false })
      const running = fetchOnce(scope).finally(() => {
        if (inflight === running) { inflight = null; inflightScope = null }
      })
      inflight = running
      inflightScope = scope
      return running
    },
    // Forget the copy (signed out, workspace switched): every flag is off until read again.
    reset() { publish({ flags: Object.freeze({}), at: 0, scope: null, ready: false, ok: false }) },
    current: () => state.flags,
    snapshot: () => state,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn) },
  }
}
