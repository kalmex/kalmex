// ONE home for backend calls.
//
// authFetch(url, opts) is fetch() for the Kalmex backend: it adds `Authorization: Bearer <token>`
// and `X-Kalmex-Workspace: <active business>` to backend URLs (never to other origins), strips any
// credential that slipped into a backend URL, refreshes the session once and retries on a 401, and
// forgets a business the person no longer belongs to (403 not_a_member). Pass `workspace: false` to
// leave the business header off (account calls that must not depend on a remembered business).
//
// openBackendSocket(url) opens a backend WebSocket with the token and business in the subprotocol
// list and registers it, so every session refresh is sent to it ({"type":"kalmex.auth",...}).
//
// The token is cached and kept fresh via onAuthStateChange, so the common path is header-only (no
// awaited getSession round-trip on every call).
import { supabase } from './supabase'
import { BACKEND, WS_URL } from './backend'
import { clearWorkspace, getWorkspaceId, setWorkspacePerson } from './workspace'
import { broadcastAuthRefresh, openBackendSocket as openSocket } from './backendSocket'
import { buildRequest, isBackendUrl as isBackendUrlFor } from './backendRequest'

// The backend's WebSocket root (wss://host), for /ws/* paths.
export const WS_BASE = WS_URL.replace(/\/ws\/chat$/, '')

let _cachedToken = null

function noteSession(session) {
  _cachedToken = session?.access_token || null
  setWorkspacePerson(session?.user?.id || null)
}

try {
  supabase.auth.onAuthStateChange((event, session) => {
    noteSession(session)
    // Long-lived sockets keep working past the one-hour token: hand them the new one.
    if (event === 'TOKEN_REFRESHED' && session?.access_token) broadcastAuthRefresh(session.access_token)
  })
} catch { /* non-fatal - falls back to getSession below */ }

export function isBackendUrl(url) {
  return isBackendUrlFor(url, BACKEND)
}

export async function getAuthToken() {
  if (_cachedToken) return _cachedToken
  try {
    const { data } = await supabase.auth.getSession()
    if (data?.session) noteSession(data.session)
    _cachedToken = data?.session?.access_token || null
    if (!_cachedToken) {                                     // no live session token - the access token may have
      const { data: rd } = await supabase.auth.refreshSession()   // expired; force one refresh before giving up
      if (rd?.session) noteSession(rd.session)
      _cachedToken = rd?.session?.access_token || null
    }
  } catch { _cachedToken = null }
  return _cachedToken
}

// The freshest token without waiting (null until the session is known).
export function cachedAuthToken() { return _cachedToken }

let _refreshing = null
function refreshToken() {
  if (!_refreshing) {
    _refreshing = (async () => {
      try {
        const { data } = await supabase.auth.refreshSession()
        if (data?.session) noteSession(data.session)
        else _cachedToken = null
        return data?.session?.access_token || null
      } catch { _cachedToken = null; return null }
    })()
    _refreshing.finally(() => { _refreshing = null })
  }
  return _refreshing
}

async function errorCode(response) {
  try { return (await response.clone().json())?.code || '' } catch { return '' }
}

function announce(name, detail) {
  try { window.dispatchEvent(new CustomEvent(name, { detail })) } catch { /* not in a browser */ }
}

function withoutAuthorization(headers) {
  if (!headers || typeof headers !== 'object' || Array.isArray(headers) || (typeof Headers !== 'undefined' && headers instanceof Headers)) {
    const h = new Headers(headers || {})
    h.delete('authorization')
    return h
  }
  return Object.fromEntries(Object.entries(headers).filter(([k]) => k.toLowerCase() !== 'authorization'))
}

export async function authFetch(url, opts = {}) {
  const { workspace = true, ...init } = opts || {}
  if (!isBackendUrl(url)) return fetch(url, init)
  const send = (token, options) => {
    const request = buildRequest(url, options, { token, workspaceId: workspace ? getWorkspaceId() : null, backendBase: BACKEND })
    return fetch(request.url, request.init)
  }
  const token = await getAuthToken()
  let response = await send(token, init)
  if (response.status === 401) {
    const fresh = await refreshToken()
    // Retry once with the fresh token (replacing any token the caller passed in).
    if (fresh) response = await send(fresh, { ...init, headers: withoutAuthorization(init.headers) })
  }
  if (response.status === 403) {
    const code = await errorCode(response)
    if (code === 'not_a_member' && workspace) {
      clearWorkspace()
      announce('kalmex-workspace-lost', { url: String(url) })
    } else if (code === 'no_workspace') announce('kalmex-no-workspace', { url: String(url) })
  }
  return response
}

// JSON helper for the account screens: throws an Error carrying the backend's own message.
export async function backendJson(url, opts = {}) {
  const response = await authFetch(url, opts)
  let data = null
  try { data = await response.json() } catch { data = null }
  if (!response.ok) {
    const detail = data?.detail
    const message = typeof detail === 'string' ? detail
      : Array.isArray(detail) ? detail.map(d => d?.msg).filter(Boolean).join('. ')
        : ''
    const error = new Error(message || `The request failed (${response.status}).`)
    error.status = response.status
    error.code = data?.code || ''
    throw error
  }
  return data
}

// Open a backend WebSocket (a path like '/ws/chat?page=2', or a full ws(s) URL) with the
// token and the active business in the subprotocols. Pass `token` when the caller holds a fresh one.
export function openBackendSocket(url, { token = _cachedToken, workspaceId = getWorkspaceId() } = {}) {
  const full = /^wss?:\/\//i.test(url) ? url : WS_BASE + url
  return openSocket(full, { token, workspaceId })
}
