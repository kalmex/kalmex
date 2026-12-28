// Account security in the web app: the parts that are plain logic, so they are
// tested without a browser (account.test.mjs).
//
//   deviceKey(storage)              this browser's random key: made once, kept in localStorage, sent only to
//                                   the backend (POST /account/devices, in the body) after each sign-in. A new
//                                   key means a new device, and the account's owner gets an e-mail.
//   registerDevice(backend, token)  names this browser once per sign-in session (the session id from the token)
//   twoStepStatus(account)          'setup' | 'confirm' | null from GET /account/me: an owner or admin who must
//                                   set up two-step sign-in first, or a session that must do its second step
//   sessionIdOf(token)              the sign-in session an access token belongs to
//   groupSecret(secret)             'ABCD EFGH ...' for typing a key into an authenticator app by hand
//   readAlertCode(hash)             the one-time code of a "this was not me" link (#alert=...)

const DEVICE_KEY = 'kalmex.device'
const REGISTERED = 'kalmex.device.registered'

function safe(fn, fallback = null) { try { return fn() } catch { return fallback } }

export function newKey(random = (n) => globalThis.crypto.getRandomValues(new Uint8Array(n))) {
  const bytes = random(32)
  let s = ''
  for (const b of bytes) s += String.fromCharCode(b)
  return btoa(s).replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_')
}

export function deviceKey(storage = safe(() => globalThis.localStorage)) {
  const existing = safe(() => storage && storage.getItem(DEVICE_KEY))
  if (existing && /^[A-Za-z0-9_-]{32,128}$/.test(existing)) return existing
  const key = newKey()
  safe(() => storage && storage.setItem(DEVICE_KEY, key))
  return key
}

export function sessionIdOf(token) {
  const part = String(token || '').split('.')[1]
  if (!part) return null
  return safe(() => {
    const json = atob(part.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (part.length % 4)) % 4))
    const id = JSON.parse(json).session_id
    return typeof id === 'string' ? id : null
  })
}

/** Name this browser once per sign-in session. Never throws: a failure only means no alert for it. */
export async function registerDevice(backend, token, { storage = safe(() => globalThis.localStorage),
  session = safe(() => globalThis.sessionStorage) } = {}) {
  const sid = sessionIdOf(token)
  if (!sid || !backend) return { skipped: true }
  if (safe(() => session && session.getItem(REGISTERED)) === sid) return { skipped: true }
  try {
    const out = await backend.json('/account/devices', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key: deviceKey(storage) }), workspace: false
    })
    safe(() => session && session.setItem(REGISTERED, sid))
    return out || {}
  } catch { return { failed: true } }
}

export function twoStepStatus(account) {
  const state = account && account.two_step && account.two_step.state
  return state === 'setup' || state === 'confirm' ? state : null
}

export function groupSecret(secret) {
  return String(secret || '').replace(/\s+/g, '').replace(/(.{4})/g, '$1 ').trim()
}

export function readAlertCode(hash) {
  const m = /(?:^#|&)alert=([A-Za-z0-9_-]{20,128})(?:&|$)/.exec(String(hash || ''))
  return m ? m[1] : null
}

/** A factor's name for the list: what the person called it, else its kind. */
// A way in, as people read it: its kind and, when known, when it was added (in the business's zone and the
// person's date format: when(at) from the screen's formats). The stored name is a machine stamp, never shown.
export function factorLabel(f, t, when) {
  const kind = t(f && f.type === 'webauthn' ? 'sec.factor.passkey' : 'sec.factor.app')
  return f && f.createdAt && when ? t('sec.factor.added', { kind, when: when(f.createdAt) }) : kind
}
