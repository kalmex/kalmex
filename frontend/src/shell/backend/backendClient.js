// THE one way the shell and the HUD talk to the Kalmex backend (build S06's rules, feature 1.2):
//   - every request to the backend carries the person's token (Authorization: Bearer) and the active
//     business (X-Kalmex-Workspace); requests to any other address carry neither;
//   - a credential never rides in a backend URL (it is stripped as a last line of defence);
//   - a 401 refreshes the session once and tries again; when the sign-in service refuses that too, the
//     sign-in is over and the whole browser is signed out (auth/authClient.js refresh);
//   - every 403, and the live line's "closed" (refused()), says 'refused': WorkspaceProvider then asks the
//     server what this person may see now (workspace/standing.js). No request decides it for itself;
//   - sockets carry the token and the business in the kalmex subprotocols, every refreshed token is
//     handed to the open sockets ({"type":"kalmex.auth"}), and signing out (here or in another tab)
//     closes them at once, without waiting for the server's re-check; signing out also forgets the chats'
//     kept outboxes (lib/keptOutbox.js), which hold the person's words.
// The rules themselves are S06's (lib/backendRequest.js, lib/backendSocket.js, lib/workspace.js).
//
// Contract:
//   createBackend({ auth, base })      auth: the sign-in client (accessToken, refresh, onChange)
//   backend.base                       'https://api.example' (no trailing slash)
//   backend.request(path, init)        -> Response   (init.workspace = false: leave the business header off)
//   backend.json(path, init)           -> data, or throws Error { status, code, message }
//   backend.socket(path)               -> Promise<WebSocket>
//   backend.on(fn(event))              -> unsubscribe; events: 'refused', 'action-decision'
//   backend.refused()                  the live line was closed for a change of access
import { buildRequest, isBackendUrl } from '../../lib/backendRequest.js'
import { broadcastAuthRefresh, openBackendSocket } from '../../lib/backendSocket.js'
import { retryRead, transientRead } from './readJson.js'
import { forgetBusinessNames, getWorkspaceId, getWorkspacePerson } from '../../lib/workspace.js'
import { forgetKeptOutboxes } from '../../lib/keptOutbox.js'

/** The backend's http(s) address from the socket address the app is configured with. */
export function backendBaseFrom(wsUrl) {
  return String(wsUrl || '').replace(/^wss?:\/\//, (m) => (m === 'wss://' ? 'https://' : 'http://')).replace(/\/ws\/chat$/, '').replace(/\/+$/, '')
}

export function createBackend({ auth, base, fetch: fetchImpl, WebSocketImpl, workspaceId = getWorkspaceId } = {}) {
  const root = String(base || '').replace(/\/+$/, '')
  const doFetch = fetchImpl || ((...a) => fetch(...a))
  const listeners = new Set()
  const tell = (event) => { for (const fn of [...listeners]) { try { fn(event) } catch { /* one listener failing stops none */ } } }
  const refused = () => tell('refused')
  const absolute = (path) => (/^[a-z][a-z0-9+.-]*:/i.test(String(path)) ? String(path) : root + (String(path).startsWith('/') ? '' : '/') + path)
  const socketRoot = root.replace(/^http/, 'ws')

  // the sockets this client opened, until they close
  const open = new Set()
  const closeAll = (code, reason) => {
    for (const socket of [...open]) { try { socket.close(code, reason) } catch { /* already closing */ } open.delete(socket) }
  }
  // a refreshed token reaches the sockets that are already open; signing out closes them at once
  if (auth && auth.onChange) {
    auth.onChange((session, event) => {
      // a second step done gives the session a new token too: the open sockets get it at once
      if ((event === 'TOKEN_REFRESHED' || event === 'MFA_CHALLENGE_VERIFIED') && session && session.access_token) broadcastAuthRefresh(session.access_token)
      if (event === 'SIGNED_OUT' || !session) closeAll(4401, 'signed out')
      // the messages kept for delivery hold the person's words: signing out forgets them
      if (event === 'SIGNED_OUT') { forgetKeptOutboxes(); forgetBusinessNames() }
    })
  }

  const readScope = () => JSON.stringify([getWorkspacePerson(), workspaceId()])
  function request(path, init = {}) {
    // History owns the retry around decoding its JSON. These other windows
    // also use raw Responses, so retry here before a refusal is rendered.
    if ((init?.method || 'GET').toUpperCase() === 'GET' &&
        /^\/(account\/me|workspace\/settings|connections|facts(?:\/[^?]+)?|background\/jobs|ai\/state)(?:\?|$)/.test(path)) {
      return retryRead(signal => sendRequest(path, { ...init, signal }), init?.signal, readScope, async response => {
        if (!response.ok) return transientRead(response)
        if (!response.clone) return false
        const body = await response.clone().json()
        return body == null || (path === '/background/jobs' && !!body.unavailable?.length)
      })
    }
    return sendRequest(path, init)
  }

  async function sendRequest(path, init) {
    const { workspace = true, expectedScope, quiet = false, ...options } = init || {}
    const url = absolute(path)
    if (!isBackendUrl(url, root)) return doFetch(url, options)
    const scope = readScope()
    const check = () => {
      // A picker may stay open across a business switch. Also recheck after token refresh.
      if (expectedScope && expectedScope !== readScope()) throw new DOMException('Scope changed', 'AbortError')
      if ((options.method || 'GET').toUpperCase() === 'GET' && scope !== readScope()) {
        throw new DOMException('Read cancelled', 'AbortError')
      }
    }
    const send = (token) => {
      check()
      const r = buildRequest(url, options, { token, workspaceId: workspace ? workspaceId() : null, backendBase: root })
      return doFetch(r.url, r.init)
    }
    let response = await send(auth ? await auth.accessToken() : null)
    if (response.status === 401 && auth && auth.refresh) {
      const fresh = await auth.refresh()
      if (fresh) response = await send(fresh)
    }
    check()
    if (response.status === 403 && !quiet) refused()      // quiet: the question "what may I see now?" itself
    if (options.method === 'POST' && /^\/brain\/v2\/(actions|approvals|work)\/.+\/(decide|stop|info)$/.test(path)) {
      tell('action-decision')
    }
    return response
  }

  async function json(path, init = {}) {
    const response = await request(path, init)
    let data = null
    try { data = await response.json() } catch { data = null }
    if (!response.ok) {
      const detail = data && data.detail
      const message = typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map((d) => d && d.msg).filter(Boolean).join('. ') : ''
      throw Object.assign(new Error(message), { status: response.status, code: (data && data.code) || '',
        field: data?.field, reason: data?.reason, limit: data?.limit })
    }
    return data
  }

  async function socket(path) {
    const url = /^wss?:\/\//i.test(String(path)) ? String(path) : socketRoot + (String(path).startsWith('/') ? '' : '/') + path
    const ws = openBackendSocket(url, { token: auth ? await auth.accessToken() : null, workspaceId: workspaceId(), WebSocketImpl })
    open.add(ws)
    try { ws.addEventListener('close', () => open.delete(ws)) } catch { /* a socket without events */ }
    return ws
  }

  return {
    base: root, request, json, socket, readScope, refused,
    on(fn) { listeners.add(fn); return () => listeners.delete(fn) }
  }
}
