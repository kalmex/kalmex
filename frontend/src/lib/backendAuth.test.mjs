// The sign-in token travels ONLY as a header (HTTP) or a subprotocol (WebSocket), and the active
// business rides beside it. Runs the real api.js / backendSocket.js against a fake Supabase session
// and a recording fetch - no network, no account.
import { build } from 'esbuild'
import vm from 'node:vm'
import { fileURLToPath } from 'node:url'
import {
  backendHeaders, buildRequest, hasUrlCredential, isBackendUrl, stripUrlCredentials,
} from './backendRequest.js'

let failed = 0
const check = (label, condition) => {
  if (condition) console.log('PASS ' + label)
  else { failed += 1; console.log('FAIL ' + label) }
}

const BACKEND = 'https://api.kalmex.test'

// ── which URLs are the backend ──
check('the backend origin is the backend', isBackendUrl(`${BACKEND}/background/jobs`, BACKEND))
check('...whatever scheme a file derived it with', isBackendUrl('http://api.kalmex.test/background/jobs', BACKEND) && isBackendUrl('wss://api.kalmex.test/ws/chat', BACKEND))
check('a relative URL is the backend', isBackendUrl('/background/jobs?status=open', BACKEND) && isBackendUrl('background/jobs', BACKEND))
check('another origin is not', !isBackendUrl('https://api.open-meteo.com/v1/forecast', BACKEND))
check('a look-alike host is not', !isBackendUrl('https://api.kalmex.test.example.com/x', BACKEND) && !isBackendUrl('https://api.kalmex.test:8443/x', BACKEND))
check('Supabase is not the backend', !isBackendUrl('https://project.supabase.co/rest/v1/kalmex_jobs', BACKEND))
check('blob: and data: URLs are not', !isBackendUrl('blob:https://app/123', BACKEND) && !isBackendUrl('data:image/png;base64,AA', BACKEND))
check('protocol-relative URLs are judged by host', isBackendUrl('//api.kalmex.test/x', BACKEND) && !isBackendUrl('//elsewhere.test/x', BACKEND))

// ── credentials in URLs ──
// a JWT-shaped test value, assembled at run time so secret scanners do not mistake it for a token
const b64 = (s) => Buffer.from(s).toString('base64url')
const jwt = [b64('{"alg":"HS256"}'), b64('{"sub":"test"}'), b64('signature-test')].join('.')
check('a token parameter is a credential', hasUrlCredential('/background/jobs?token=abc'))
check('...so is any JWT-shaped value', hasUrlCredential(`/background/jobs?x=${jwt}`) && hasUrlCredential(`/background/jobs/${jwt}`))
check('ordinary parameters are not', !hasUrlCredential('/background/jobs?view=requested&status=open'))
check('"?token=X&a=b" becomes "?a=b"', stripUrlCredentials('/background/jobs?token=X&a=b') === '/background/jobs?a=b')
check('"&token=X" in the middle is removed', stripUrlCredentials('/background/jobs?a=b&token=X&c=d') === '/background/jobs?a=b&c=d')
check('a lone token leaves no "?"', stripUrlCredentials(`${BACKEND}/background/jobs?access_token=X`) === `${BACKEND}/background/jobs`)
check('the fragment survives', stripUrlCredentials('/x?jwt=1&keep=2#part') === '/x?keep=2#part')

// ── headers ──
{
  const h = backendHeaders({ 'Content-Type': 'application/json' }, { token: 'tok', workspaceId: 'ws-1' })
  check('backend headers carry the token and the business', h.Authorization === 'Bearer tok' && h['X-Kalmex-Workspace'] === 'ws-1')
  check('...and keep the caller\'s own headers', h['Content-Type'] === 'application/json')
  check('no business known: no business header', !('X-Kalmex-Workspace' in backendHeaders({}, { token: 'tok', workspaceId: null })))
  const fromHeaders = backendHeaders(new Headers({ Accept: 'text/plain' }), { token: 'tok', workspaceId: 'ws-1' })
  check('a Headers object works too', fromHeaders.accept === 'text/plain' && fromHeaders.Authorization === 'Bearer tok')
  const other = buildRequest('https://elsewhere.test/x', { headers: { A: '1' } }, { token: 'tok', workspaceId: 'ws-1', backendBase: BACKEND })
  check('another origin gets neither header', !other.backend && !JSON.stringify(other.init).includes('tok') && !JSON.stringify(other.init).includes('ws-1'))
  const leaked = buildRequest(`${BACKEND}/background/jobs?token=old&a=1`, {}, { token: 'tok', workspaceId: 'ws-1', backendBase: BACKEND })
  check('a token that slipped into a backend URL is stripped', leaked.url === `${BACKEND}/background/jobs?a=1`)
}

// ── the real authFetch and openBackendSocket ──
const root = fileURLToPath(new URL('../..', import.meta.url))
const bundle = await build({
  stdin: { contents: "export * from './src/lib/api.js'; export * as ws from './src/lib/workspace.js'; export * as sockets from './src/lib/backendSocket.js'", resolveDir: root, loader: 'js' },
  bundle: true, write: false, format: 'cjs', platform: 'node',
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /\/(supabase|backend)$/ }, a => ({ path: a.path.endsWith('supabase') ? 'supabase' : 'backend', namespace: 'fake' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, a => ({ contents: a.path === 'supabase'
      ? 'export const supabase = globalThis.fakeSupabase'
      : "export const BACKEND = 'https://api.kalmex.test'; export const WS_URL = 'wss://api.kalmex.test/ws/chat'" }))
  } }],
})

const calls = [], events = [], sockets = []
let authListener = null, refreshes = 0, respond = () => ({ status: 200 })
const session = token => ({ access_token: token, user: { id: 'person-1' } })
class FakeSocket {
  constructor(url, protocols) { this.url = url; this.protocols = protocols; this.readyState = 1; this.sent = []; sockets.push(this) }
  send(text) { this.sent.push(text) }
  addEventListener(name, fn) { (this.listeners ||= {})[name] = fn }
  close() { this.readyState = 3; this.listeners?.close?.() }
}
const context = vm.createContext({
  module: { exports: {} }, console, Headers, URL, Promise, setTimeout, clearTimeout, WebSocket: FakeSocket,
  CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init?.detail } },
  window: { dispatchEvent: e => events.push(e) },
  fakeSupabase: { auth: {
    onAuthStateChange: fn => { authListener = fn; return { data: { subscription: { unsubscribe() {} } } } },
    getSession: async () => ({ data: { session: session('tok-1') } }),
    refreshSession: async () => { refreshes++; return { data: { session: session('tok-2') } } },
  } },
  fetch: async (url, init = {}) => {
    calls.push({ url, headers: init.headers || {} })
    const r = respond(url, init, calls.length)
    return { status: r.status, ok: r.status < 300, clone() { return this }, json: async () => r.body || {} }
  },
})
context.exports = context.module.exports
vm.runInContext(bundle.outputFiles[0].text, context)
const api = context.module.exports

api.ws.setWorkspacePerson('person-1')
api.ws.setWorkspace({ id: 'ws-1', name: 'Padel Club', role: 'owner' })

await api.authFetch(`${BACKEND}/background/jobs?view=requested&status=open`)
let last = calls.at(-1)
check('authFetch sends the token as a header', last.headers.Authorization === 'Bearer tok-1')
check('...and the active business', last.headers['X-Kalmex-Workspace'] === 'ws-1')
check('...and leaves the other query parameters alone', last.url === `${BACKEND}/background/jobs?view=requested&status=open`)
check('...with no token in the URL', !/token/i.test(last.url))

await api.authFetch('/brain/v2/chats')
check('a relative URL is treated as the backend', calls.at(-1).headers.Authorization === 'Bearer tok-1')

await api.authFetch('https://elsewhere.test/feed', { headers: { Accept: 'application/json' } })
last = calls.at(-1)
check('another origin never receives the token or the business',
  !last.headers.Authorization && !last.headers['X-Kalmex-Workspace'] && last.headers.Accept === 'application/json')

await api.authFetch(`${BACKEND}/background/schedules?token=stale&x=1`)
check('a stray token parameter never leaves the browser', calls.at(-1).url === `${BACKEND}/background/schedules?x=1`)

await api.authFetch(`${BACKEND}/account/me`, { workspace: false })
check('account calls can leave the business header off', !('X-Kalmex-Workspace' in calls.at(-1).headers) && calls.at(-1).headers.Authorization === 'Bearer tok-1')

// 401: refresh once and retry with the fresh token
respond = (url, init, n) => (n === calls.length && init.headers.Authorization === 'Bearer tok-1' ? { status: 401, body: { code: 'token_expired' } } : { status: 200 })
const before = calls.length
const retried = await api.authFetch(`${BACKEND}/background/jobs`)
check('a 401 refreshes the session once and retries', refreshes === 1 && calls.length === before + 2 && retried.status === 200)
check('...with the fresh token', calls.at(-1).headers.Authorization === 'Bearer tok-2')
check('...and the same business', calls.at(-1).headers['X-Kalmex-Workspace'] === 'ws-1')

respond = () => ({ status: 401, body: { code: 'session_ended' } })
const n401 = calls.length
const ended = await api.authFetch(`${BACKEND}/background/jobs`)
check('a second 401 is returned, not retried forever', ended.status === 401 && calls.length === n401 + 2)

// 403 not_a_member: forget the business
respond = () => ({ status: 403, body: { code: 'not_a_member', detail: 'Not a member' } })
await api.authFetch(`${BACKEND}/background/jobs`)
check('403 not_a_member forgets the remembered business', api.ws.getWorkspaceId() === null)
check('...and tells the app to re-resolve it', events.some(e => e.type === 'kalmex-workspace-lost'))
respond = () => ({ status: 403, body: { code: 'no_workspace' } })
await api.authFetch(`${BACKEND}/background/jobs`)
check('403 no_workspace asks for onboarding', events.some(e => e.type === 'kalmex-no-workspace'))
respond = () => ({ status: 200 })

// ── WebSockets: token and business in the subprotocols, refreshes sent over the socket ──
api.ws.setWorkspace({ id: 'ws-1', name: 'Padel Club', role: 'owner' })
const chat = api.openBackendSocket('wss://api.kalmex.test/ws/chat', { token: 'tok-2' })
check('the chat socket URL carries no token', chat.url === 'wss://api.kalmex.test/ws/chat')
check('the token and business ride the subprotocols',
  JSON.stringify(chat.protocols) === JSON.stringify(['kalmex.v1', 'kalmex.bearer.tok-2', 'kalmex.workspace.ws-1']))
const pagedChat = api.openBackendSocket('/ws/chat?offset=2&limit=10', { token: 'tok-2' })
check('a socket path is opened on the backend WebSocket root, other parameters kept', pagedChat.url === 'wss://api.kalmex.test/ws/chat?offset=2&limit=10')
api.ws.setWorkspace(null)
const noBusiness = api.openBackendSocket('/ws/chat?protocol=2', { token: 'tok-2' })
check('an unknown business is left out of the subprotocols', JSON.stringify(noBusiness.protocols) === '["kalmex.v1","kalmex.bearer.tok-2"]')
let refused = false
try { api.openBackendSocket('/ws/chat?token=abc', { token: 'tok-2' }) } catch { refused = true }
check('a socket URL with a token is refused before it opens', refused)

pagedChat.close()
authListener('TOKEN_REFRESHED', session('tok-3'))
const message = '{"type":"kalmex.auth","token":"tok-3"}'
check('a session refresh is sent to every open socket, in the exact shape', chat.sent.at(-1) === message && noBusiness.sent.at(-1) === message)
check('...but not to a closed one', pagedChat.sent.length === 0)
const relay = []
const stop = api.sockets.registerAuthSink({ send: text => relay.push(text) })
authListener('TOKEN_REFRESHED', session('tok-4'))
stop()
authListener('TOKEN_REFRESHED', session('tok-5'))
check('a worker relay receives refreshes until it unregisters', relay.length === 1 && relay[0].includes('tok-4'))
const fresh = await api.authFetch(`${BACKEND}/background/jobs`)
check('HTTP calls use the refreshed token too', fresh.status === 200 && calls.at(-1).headers.Authorization === 'Bearer tok-5')

console.log(failed ? `\n${failed} failed` : '\nall passed')
if (failed) throw new Error(`${failed} checks failed`)
