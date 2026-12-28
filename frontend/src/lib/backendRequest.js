// Pure rules for talking to the Kalmex backend (no Supabase, no React - unit tested on their own).
//
// The backend accepts the sign-in token ONLY in the Authorization header (or, for WebSockets, the
// kalmex.bearer.* subprotocol). A request whose URL carries a credential is refused with 401, and a
// token in a URL ends up in logs, history and Referer headers. So:
//   - backend URLs get `Authorization: Bearer <token>` and `X-Kalmex-Workspace: <id>` headers;
//   - every other origin gets neither (never leak the token to a third party);
//   - credential-shaped query parameters are stripped from backend URLs as a last line of defense.

export const WORKSPACE_HEADER = 'X-Kalmex-Workspace'

// The query parameter names the backend refuses (services/auth.py TOKEN_QUERY_NAMES, the ones a
// browser could ever send). `session` is refused there as well, so no frontend URL may use it.
export const CREDENTIAL_PARAMS = ['token', 'access_token', 'refresh_token', 'id_token', 'jwt', 'apikey', 'api_key',
  'authorization', 'bearer', 'session']
const JWT_SHAPE = /eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}/

const SCHEME = /^([a-z][a-z0-9+.-]*):/i

function hostOf(url) {
  try { return new URL(url).host.toLowerCase() } catch { return '' }
}

// True for a URL on the backend: the backend's host (any of http/https/ws/wss - several files derive
// the base with a different scheme), or a relative URL. Everything else (Supabase, third parties,
// blob:, data:) is not the backend.
export function isBackendUrl(url, backendBase) {
  const s = String(url ?? '').trim()
  if (!s) return false
  if (s.startsWith('//')) return !!backendBase && hostOf('https:' + s) === hostOf(backendBase)
  const scheme = s.match(SCHEME)
  if (!scheme) return true                                     // relative: same deployment, the backend
  if (!/^(https?|wss?)$/i.test(scheme[1])) return false
  if (!backendBase) return false
  const want = hostOf(backendBase)
  return !!want && hostOf(s) === want
}

function splitUrl(url) {
  const s = String(url ?? '')
  const hashAt = s.indexOf('#')
  const hash = hashAt >= 0 ? s.slice(hashAt) : ''
  const rest = hashAt >= 0 ? s.slice(0, hashAt) : s
  const queryAt = rest.indexOf('?')
  return { path: queryAt >= 0 ? rest.slice(0, queryAt) : rest, query: queryAt >= 0 ? rest.slice(queryAt + 1) : '', hash }
}

function paramName(pair) {
  const raw = pair.split('=')[0]
  try { return decodeURIComponent(raw.replace(/\+/g, ' ')).toLowerCase() } catch { return raw.toLowerCase() }
}

// True when the URL carries something the backend would refuse as a credential.
export function hasUrlCredential(url) {
  const s = String(url ?? '')
  let decoded = s
  try { decoded = decodeURIComponent(s) } catch { /* keep raw */ }
  if (JWT_SHAPE.test(s) || JWT_SHAPE.test(decoded)) return true
  const { query } = splitUrl(s)
  if (!query) return false
  return query.split('&').some(pair => pair && CREDENTIAL_PARAMS.includes(paramName(pair)))
}

// The URL without credential-named query parameters ("?token=X&a=b" -> "?a=b"); the rest unchanged.
export function stripUrlCredentials(url) {
  const { path, query, hash } = splitUrl(url)
  if (!query) return String(url ?? '')
  const kept = query.split('&').filter(pair => pair && !CREDENTIAL_PARAMS.includes(paramName(pair)) && !JWT_SHAPE.test(pair))
  return path + (kept.length ? '?' + kept.join('&') : '') + hash
}

function headerEntries(headers) {
  if (!headers) return []
  if (typeof Headers !== 'undefined' && headers instanceof Headers) return [...headers.entries()]
  if (Array.isArray(headers)) return headers.map(([k, v]) => [k, v])
  return Object.entries(headers)
}

// Headers for a backend request: the caller's own headers, plus Authorization (unless the caller set
// one) and X-Kalmex-Workspace (when a business is known and the caller did not opt out).
export function backendHeaders(headers, { token, workspaceId } = {}) {
  const out = {}
  for (const [k, v] of headerEntries(headers)) out[k] = v
  const has = name => Object.keys(out).some(k => k.toLowerCase() === name.toLowerCase())
  if (token && !has('authorization')) out.Authorization = `Bearer ${token}`
  if (workspaceId && !has(WORKSPACE_HEADER)) out[WORKSPACE_HEADER] = workspaceId
  return out
}

// {url, init} for fetch(). Non-backend URLs pass through untouched (no token, no workspace).
export function buildRequest(url, init = {}, { token, workspaceId, backendBase } = {}) {
  const opts = { ...(init || {}) }
  if (!isBackendUrl(url, backendBase)) return { url, init: opts, backend: false }
  const safeUrl = hasUrlCredential(url) ? stripUrlCredentials(url) : url
  return { url: safeUrl, init: { ...opts, headers: backendHeaders(opts.headers, { token, workspaceId }) }, backend: true }
}
