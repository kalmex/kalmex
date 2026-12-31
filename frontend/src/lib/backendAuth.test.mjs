// The sign-in token travels ONLY as a header, and the active business rides beside it: the pure rules of
// backendRequest.js. What the app's own client does with them: shell/backend/backend.test.mjs.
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

console.log(failed ? `\n${failed} failed` : '\nall passed')
if (failed) throw new Error(`${failed} checks failed`)
