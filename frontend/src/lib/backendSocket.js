// Backend WebSockets.
//
// A browser cannot set headers on a WebSocket, and the backend refuses a token in the URL. So the
// token and the business ride the subprotocol list:
//   new WebSocket(url, ['kalmex.v1', 'kalmex.bearer.<access token>', 'kalmex.workspace.<id>'])
// and the server answers with the plain 'kalmex.v1'.
//
// A socket outlives the one-hour access token. Every socket opened here is registered; when
// supabase-js refreshes the session, api.js calls broadcastAuthRefresh(newToken) and each open socket
// receives {"type":"kalmex.auth","token":"..."} (the server checks it and swallows it).
import { getWorkspaceId } from './workspace'
import { hasUrlCredential } from './backendRequest'

export const WS_PROTOCOL = 'kalmex.v1'
export const WS_BEARER = 'kalmex.bearer.'
export const WS_WORKSPACE = 'kalmex.workspace.'

const OPEN = 1
const CLOSING = 2
const CLOSED = 3

export function backendProtocols(token, workspaceId) {
  const list = [WS_PROTOCOL]
  if (token) list.push(WS_BEARER + token)
  if (workspaceId) list.push(WS_WORKSPACE + workspaceId)
  return list
}

export function authRefreshMessage(token) {
  return JSON.stringify({ type: 'kalmex.auth', token })
}

// A sink is anything with send(text) and, optionally, readyState: a WebSocket, or a relay to a socket
// that lives in a worker.
const sinks = new Set()

export function registerAuthSink(sink) {
  sinks.add(sink)
  return () => { sinks.delete(sink) }
}

export function authSinkCount() { return sinks.size }

export function broadcastAuthRefresh(token) {
  if (!token) return 0
  const message = authRefreshMessage(token)
  let sent = 0
  for (const sink of [...sinks]) {
    const state = sink?.readyState
    if (state === CLOSING || state === CLOSED) { sinks.delete(sink); continue }
    if (state !== undefined && state !== OPEN) {
      // Still connecting with the previous token: hand it the new one the moment it opens.
      try { sink.addEventListener?.('open', () => { try { sink.send(message) } catch { /* closed meanwhile */ } }, { once: true }) } catch { /* no listener support */ }
      continue
    }
    try { sink.send(message); sent++ } catch { /* a dead socket: its own close handler unregisters it */ }
  }
  return sent
}

// Open a backend socket with the token and business in the subprotocols. The URL must not carry a
// credential (other query parameters - lang, sr, protocol - stay).
export function openBackendSocket(url, { token, workspaceId = getWorkspaceId(), WebSocketImpl } = {}) {
  if (hasUrlCredential(url)) throw new Error('A backend socket URL must not carry a credential')
  const Impl = WebSocketImpl || globalThis.WebSocket
  const socket = new Impl(url, backendProtocols(token, workspaceId))
  const unregister = registerAuthSink(socket)
  try { socket.addEventListener?.('close', unregister) } catch { /* broadcast drops closed sockets anyway */ }
  return socket
}

// Tests only.
export function resetAuthSinks() { sinks.clear() }
