// Links that arrive by e-mail: Supabase confirmation and recovery links.
//   <app>/?token_hash=<hash>&type=signup|recovery  a confirmation or password-recovery link
//
// Links are read once at start-up (main.jsx, before the router can redirect and drop them), stashed in
// sessionStorage, and removed from the address bar with history.replaceState so they never sit in
// history, bookmarks or a Referer. Storage access is wrapped: a blocked store only loses the stash.

const AUTH_LINK_KEY = 'kalmex_pending_auth_link'
const RECOVERY_KEY = 'kalmex_password_recovery'
const AUTH_LINK_TYPES = ['signup', 'recovery', 'invite', 'magiclink', 'email', 'email_change']

function session() {
  try { return globalThis.sessionStorage || null } catch { return null }
}
function read(key) { try { return session()?.getItem(key) || null } catch { return null } }
function write(key, value) {
  try {
    const s = session()
    if (!s) return
    if (value == null) s.removeItem(key)
    else s.setItem(key, value)
  } catch { /* blocked storage */ }
}

// {token_hash, type} from a query string, or null.
export function parseAuthLink(search) {
  let params
  try { params = new URLSearchParams(String(search || '')) } catch { return null }
  const tokenHash = params.get('token_hash')
  const type = params.get('type')
  if (!tokenHash || !type || !AUTH_LINK_TYPES.includes(type)) return null
  return { token_hash: tokenHash, type }
}

export function searchWithoutAuthLink(search) {
  let params
  try { params = new URLSearchParams(String(search || '')) } catch { return '' }
  params.delete('token_hash'); params.delete('type')
  const rest = params.toString()
  return rest ? '?' + rest : ''
}

// Called once at start-up. Stashes what the address carries and cleans the address bar.
export function captureEmailLinks(loc = globalThis.location, hist = globalThis.history) {
  if (!loc) return { authLink: null }
  const authLink = parseAuthLink(loc.search)
  if (authLink) {
    write(AUTH_LINK_KEY, JSON.stringify(authLink))
    const search = searchWithoutAuthLink(loc.search)
    try { hist?.replaceState?.(hist.state, '', loc.pathname + search + loc.hash) } catch { /* not fatal */ }
  }
  return { authLink }
}

export function takeAuthLink() {
  const raw = read(AUTH_LINK_KEY)
  write(AUTH_LINK_KEY, null)
  if (!raw) return null
  try { return JSON.parse(raw) } catch { return null }
}

// "Set a new password" is owed after a recovery link, until the person sets one or signs out.
export function markPasswordRecovery(on = true) { write(RECOVERY_KEY, on ? '1' : null) }
export function passwordRecoveryPending() { return read(RECOVERY_KEY) === '1' }
