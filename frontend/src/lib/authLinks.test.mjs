// E-mail links: Supabase confirmation links are read once,
// stashed for after sign-in, and removed from the address bar.
import {
  captureEmailLinks, markPasswordRecovery, parseAuthLink,
  passwordRecoveryPending, searchWithoutAuthLink, takeAuthLink,
} from './authLinks.js'

let failed = 0
const check = (label, condition) => {
  if (condition) console.log('PASS ' + label)
  else { failed += 1; console.log('FAIL ' + label) }
}

const originalStorage = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')

// ── Supabase confirmation links ──
check('a sign-up link is read', JSON.stringify(parseAuthLink('?token_hash=abc123&type=signup')) === '{"token_hash":"abc123","type":"signup"}')
check('a recovery link is read', parseAuthLink('?type=recovery&token_hash=xyz')?.type === 'recovery')
check('an unknown type is ignored', parseAuthLink('?token_hash=abc&type=other') === null)
check('half a link is ignored', parseAuthLink('?token_hash=abc') === null && parseAuthLink('?type=signup') === null)
check('the rest of the query survives cleaning', searchWithoutAuthLink('?token_hash=abc&type=signup&ref=mail') === '?ref=mail')

// ── capture at start-up ──
function memoryStorage() {
  const map = new Map()
  return { getItem: k => (map.has(k) ? map.get(k) : null), setItem: (k, v) => map.set(k, String(v)), removeItem: k => map.delete(k) }
}
{
  globalThis.sessionStorage = memoryStorage()
  const replaced = []
  const history = { state: null, replaceState: (_s, _t, url) => replaced.push(url) }
  const found = captureEmailLinks({ pathname: '/', search: '?token_hash=abc&type=signup', hash: '#profile' }, history)
  check('the sign-up link is found', found.authLink?.type === 'signup')
  check('the token leaves the address bar and the fragment survives', replaced.length === 1 && replaced[0] === '/#profile')
  check('the confirmation link is handed over once', takeAuthLink()?.token_hash === 'abc' && takeAuthLink() === null)

  const untouched = []
  captureEmailLinks({ pathname: '/chat', search: '?composer=1', hash: '#access_token=a&type=recovery' }, { replaceState: (_s, _t, url) => untouched.push(url) })
  check('an address without our links is left alone (Supabase reads its own hash)', untouched.length === 0)

  markPasswordRecovery(true)
  check('a recovery link makes "set a new password" owed', passwordRecoveryPending())
  markPasswordRecovery(false)
  check('...until it is done', !passwordRecoveryPending())
}

// ── storage that throws ──
{
  globalThis.sessionStorage = { getItem() { throw new Error('denied') }, setItem() { throw new Error('denied') }, removeItem() { throw new Error('denied') } }
  let ok = true
  try {
    captureEmailLinks({ pathname: '/', search: '?token_hash=abc&type=recovery', hash: '' }, { replaceState() {} })
    takeAuthLink(); markPasswordRecovery(true); passwordRecoveryPending()
  } catch { ok = false }
  check('blocked storage never breaks start-up', ok)
}

if (originalStorage) Object.defineProperty(globalThis, 'sessionStorage', originalStorage)
else delete globalThis.sessionStorage
console.log(failed ? `\n${failed} failed` : '\nall passed')
if (failed) throw new Error(`${failed} checks failed`)
