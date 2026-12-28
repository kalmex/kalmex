// THE one place the app talks to the sign-in service. Screens call these functions and never the
// provider, so the accounts service replaces this file and nothing else changes.
//
// Contract (errors are { code, detail }, codes in authErrors.js):
//   initialStatus()                                -> 'out' | 'loading' (no stored session: show sign-in at once)
//   getSession()                                   -> { session | null, error, away }   away: the service gave no answer
//   onChange(fn(session, event, ended))            -> unsubscribe()   ended: this sign-in is over and the person did
//                                                     not log out in this tab
//   signUp({ email, password, name, business, country, language })
//                                                  -> { ok, needsConfirmation, error }
//   resendConfirmation({ email })                  -> { ok, error }
//   confirmEmail({ tokenHash, type })              -> { ok, session, error }      (the link in the email)
//   confirmCode({ email, code })                   -> { ok, session, error }      (the 6 digits in the email)
//   signIn({ email, password })                    -> { ok, session, error, triesLeft?, retryAfterSeconds? }
//   passwordStatus({ email, signal })              -> { retryAfterSeconds } | null
//   requestReset({ email })                        -> { ok, error }               (always ok for unknown emails)
//   openResetLink({ tokenHash })                   -> { ok, session, error }      (link_expired when too old or used)
//   setNewPassword({ password })                   -> { ok, error }
//   signOut()                                      -> { ok }   (ends THIS session on the server too: the
//                                                     backend and the database refuse its token from then on)
//   signOutEverywhere()                            -> { ok, error }  every session of the person, at once
//   accessToken()                                  -> Promise<string | null>
//   refresh()                                      -> Promise<string | null>  a fresh token (after a 401). The one judge of
//                                                     "this sign-in is over": when the sign-in service refuses to renew it,
//                                                     this browser is signed out (every tab hears SIGNED_OUT). No answer,
//                                                     an error of the server or a limit decides nothing
// Feature 1.11:
//   providers()                                    -> Promise<{ google, apple }> which outside sign-ins the
//                                                     service has switched on (both false until configured)
//   signInWith(provider)                           -> { ok, error }  leaves for Google or Apple; they send the
//                                                     person back to /auth/callback?code=..., which only this
//                                                     browser can trade for a session (PKCE: no tokens in the
//                                                     address, and a sign-in started elsewhere is refused)
//   sendSignInLink({ email })                      -> { ok, error }  an e-mail sign-in link (to /confirm?type=
//                                                     email): works while the password is locked after too
//                                                     many tries; always ok for unknown addresses
//   user()                                         -> Promise<user | null>  with its factors and identities
//   twoStep.level()                                -> { current: 'aal1'|'aal2', next, factors: [{ id, type, name }] }
//   twoStep.enrollCode(name)                       -> { ok, factorId, secret, uri, qr, error }  an authenticator app
//   twoStep.confirmCode(factorId, code)            -> { ok, error }  this session does its second step (aal2)
//   twoStep.addPasskey(name)                       -> { ok, error }  enrol and confirm a passkey (the browser asks)
//   twoStep.usePasskey(factorId)                   -> { ok, error }
//   twoStep.remove(factorId)                       -> { ok, error }
//   twoStep.passkeysWork()                         -> boolean  this browser can use passkeys
//
// Today it speaks the Supabase Auth API (the same contract the backend and the S01 smoke test use): the
// real project in production, scripts/local-auth.mjs in development and tests.

// Only the sign-in part of the Supabase client (the full client also carries database, storage and
// realtime code these pages do not need), loaded beside the first screen instead of before it: a visit
// without a stored session shows the sign-in form at once, and the client is ready before the first click.
import { sessionIdOf } from '../account/accountSecurity.js'
import { toAuthError } from './authErrors.js'

const STORAGE_KEY = 'kalmex-auth'
const PASSKEY_CREATE = Object.freeze({
  hints: ['client-device'], attestation: 'none',
  authenticatorSelection: { authenticatorAttachment: 'platform', residentKey: 'preferred', requireResidentKey: false, userVerification: 'preferred' }
})
const PASSKEY_REQUEST = Object.freeze({ hints: ['client-device'], userVerification: 'preferred' })

/** The sign-in service's own no to a renewal: a refusal that carries its code. A limit, a conflict, a server error or
 *  the page of a proxy in between is no answer about this sign-in. */
async function refusedRenewal(response) {
  if (![400, 401, 403, 404, 422].includes(response.status)) return false
  const body = await response.clone().json().catch(() => null)
  return !!body && (typeof body.error_code === 'string' || typeof body.code === 'string')
}

/** The pages a sign-in sends a person back to with its one-time code. A code on any other page belongs to somebody else, a mailbox that
 *  is being connected for example, and is not handed to the sign-in service. */
export const signInCodeAt = path => /^\/(?:auth\/callback|confirm|reset\/new)\/?$/.test(path || '')

export function createAuthClient({ url, key, siteUrl, storage, backendUrl, fetch: fetchImpl, online } = {}) {
  if (!url || !key) return notConfigured()
  const isOnline = online || (() => (typeof navigator === 'undefined' ? true : navigator.onLine !== false))
  const site = siteUrl || (typeof location !== 'undefined' ? location.origin : '')
  const store = storage || (() => { try { return globalThis.localStorage } catch { return null } })()
  const listeners = new Set()
  let loggingOut = false       // the person pressed Log out in this tab
  const tell = (session, event) => { for (const fn of listeners) fn(session, event, event === 'SIGNED_OUT' && !loggingOut) }
  let loading = null
  const send = fetchImpl || ((...a) => fetch(...a))
  // auth-js forgets the sign-in on every answer it does not know as "try again": only a clear no may do that
  const authFetch = async (input, init) => {
    const response = await send(input, init)
    if (response.ok || !/[?&]grant_type=refresh_token/.test(String(input)) || await refusedRenewal(response)) return response
    return new Response('{}', { status: 503 })
  }
  // configured the way the full Supabase client configures it (the same headers and settings)
  const load = () => loading || (loading = import('@supabase/auth-js').then(({ AuthClient }) => {
    const auth = new AuthClient({
      url: `${String(url).replace(/\/$/, '')}/auth/v1`,
      headers: { Authorization: `Bearer ${key}`, apikey: key, 'X-Client-Info': 'kalmex-web' },
      // PKCE: Google and Apple send back a one-time code, never tokens, and only the browser
      // holding the code verifier of that sign-in can trade it, so a forged callback signs no one in
      storageKey: STORAGE_KEY, persistSession: true, autoRefreshToken: true,
      detectSessionInUrl: signInCodeAt(globalThis.location?.pathname), flowType: 'pkce',
      fetch: authFetch,
      ...(storage ? { storage } : {})
    })
    auth.onAuthStateChange((event, session) => tell(session, event))
    return auth
  }).catch((error) => { loading = null; throw error }))   // a failed load (offline) is tried again next time
  // start loading at once, without holding up the first screen: it is ready before anyone can submit,
  // even if the connection drops right after the page opened
  if (typeof window !== 'undefined') setTimeout(() => { load().catch(() => {}) }, 0)
  // nothing to restore: no stored session, no session in the address (an old-style email link) and no
  // sign-in code this browser started (?code= with its verifier: the sign-in client trades it)
  const nothingStored = () => {
    let stored = null, verifier = null
    try { stored = store && store.getItem(STORAGE_KEY) } catch { stored = null }
    try { verifier = store && store.getItem(`${STORAGE_KEY}-code-verifier`) } catch { verifier = null }
    const inUrl = typeof location !== 'undefined' && /access_token|error_description/.test(location.hash || '')
    const code = typeof location !== 'undefined' && /[?&]code=/.test(location.search || '')
    return !stored && !inUrl && !(code && verifier)
  }
  const stored = () => { try { return JSON.parse(store.getItem(STORAGE_KEY)) } catch { return null } }
  const fail = (error) => ({ ok: false, error: toAuthError(error, { online: isOnline() }) })
  // one verification per link, even when a screen mounts twice (React strict mode)
  const verified = new Map()
  const guard = async (fn) => {
    try { return await fn(await load()) } catch (e) { return fail(e) }
  }
  const verifyOnce = async (auth, tokenHash, type) => {
    const k = `${type}:${tokenHash}`
    if (!verified.has(k)) verified.set(k, auth.verifyOtp({ token_hash: tokenHash, type }))
    const result = await verified.get(k)
    // a network failure did not use the link up: let the next try ask again
    if (result.error && result.error.name === 'AuthRetryableFetchError') verified.delete(k)
    return result
  }

  const passwordRequest = (body, signal) => (fetchImpl || fetch)(`${String(backendUrl || '').replace(/\/$/, '')}/auth/password`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body), signal
  })

  return {
    kind: 'supabase',
    /** "out" when there is certainly nobody to restore (the first screen can show at once), else "loading". */
    initialStatus: () => (nothingStored() ? 'out' : 'loading'),
    async getSession() {
      if (nothingStored()) return { session: null, error: null }
      try {
        const { data, error } = await (await load()).getSession()
        return { session: data?.session || null, error: error ? toAuthError(error, { online: isOnline() }) : null,
          away: error?.name === 'AuthRetryableFetchError' }
      } catch (e) { return { session: null, error: toAuthError(e, { online: isOnline() }), away: true } }
    },
    onChange(fn) {
      listeners.add(fn)
      return () => listeners.delete(fn)
    },
    signUp: ({ email, password, name, business, country, language }) => guard(async (auth) => {
      const { data, error } = await auth.signUp({
        email: String(email).trim(), password,
        options: { emailRedirectTo: `${site}/confirm`, data: { full_name: name, business_name: business, country, language } }
      })
      if (error) return fail(error)
      return { ok: true, needsConfirmation: !data.session, error: null }
    }),
    resendConfirmation: ({ email }) => guard(async (auth) => {
      const { error } = await auth.resend({ type: 'signup', email: String(email).trim(), options: { emailRedirectTo: `${site}/confirm` } })
      return error ? fail(error) : { ok: true, error: null }
    }),
    confirmEmail: ({ tokenHash, type = 'signup' }) => guard(async (auth) => {
      const { data, error } = await verifyOnce(auth, tokenHash, ['invite', 'email', 'magiclink'].includes(type) ? type : 'signup')
      if (error) return fail(error)
      return { ok: true, session: data.session, error: null }
    }),
    /** The short code of the sign-up e-mail, typed on the page. */
    confirmCode: ({ email, code }) => guard(async (auth) => {
      const { data, error } = await auth.verifyOtp({ email: String(email).trim(), token: code, type: 'email' })
      return error ? fail(error) : { ok: true, session: data.session, error: null }
    }),
    signIn: ({ email, password }) => guard(async (auth) => {
      // S87 login lock: through the backend, which counts every attempt per account before the sign-in service
      const response = await passwordRequest({ email: String(email).trim(), password })
      if (!response.ok) {
        const status = response.status
        // only the route's own answer to a password (400, 401, 422) is a wrong password; 429 is the lock; a
        // 5xx, a 404 (a backend without the route) or anything else means the service could not be reached
        if (![400, 401, 422, 429].includes(status)) return fail({ status: 503, code: 'service_unreachable' })
        const problem = await response.json().catch(() => ({}))
        const result = fail({ status, code: problem.error || (status === 429 ? 'over_request_rate_limit' : 'invalid_credentials') })
        if (status === 429 && problem.error === 'sign_in_paused') {
          return { ...result, paused: true, retryAfterSeconds: secondsFrom(problem) }
        }
        if (status === 401 && result.error.code === 'wrong_password' && Number.isSafeInteger(problem.tries_left) && problem.tries_left >= 0) {
          return { ...result, triesLeft: problem.tries_left, retryAfterSeconds: secondsFrom(problem) }
        }
        return result
      }
      const tokens = await response.json()
      const { data, error } = await auth.setSession({ access_token: tokens.access_token, refresh_token: tokens.refresh_token })
      if (error) return fail(error)
      return { ok: true, session: data.session, error: null }
    }),
    async passwordStatus({ email, signal }) {
      try {
        const response = await passwordRequest({ email: String(email).trim(), status_only: true }, signal)
        return response.ok ? { retryAfterSeconds: secondsFrom(await response.json()) } : null
      } catch {
        return null
      }
    },
    async providers() {
      // the service's own settings say which outside sign-ins are switched on (Supabase: Authentication,
      // Sign In / Providers); nothing shows while they are off or the answer cannot be read
      try {
        const r = await (fetchImpl || fetch)(`${String(url).replace(/\/$/, '')}/auth/v1/settings`, { headers: { apikey: key } })
        const ext = (r.ok && (await r.json()).external) || {}
        return { google: ext.google === true, apple: ext.apple === true }
      } catch { return { google: false, apple: false } }
    },
    signInWith: (provider) => guard(async (auth) => {
      if (!['google', 'apple'].includes(provider)) return fail({ code: 'validation_failed', message: provider })
      const { error } = await auth.signInWithOAuth({ provider, options: { redirectTo: `${site}/auth/callback` } })
      return error ? fail(error) : { ok: true, error: null }
    }),
    sendSignInLink: ({ email }) => guard(async (auth) => {
      const { error } = await auth.signInWithOtp({
        email: String(email).trim(), options: { shouldCreateUser: false, emailRedirectTo: `${site}/confirm` }
      })
      // an address without an account gets the same answer as one with (nobody learns who has an account)
      if (error && !['otp_disabled', 'signup_disabled'].includes(String(error.code || ''))) return fail(error)
      return { ok: true, error: null }
    }),
    async user() {
      if (nothingStored()) return null
      try { const { data } = await (await load()).getUser(); return (data && data.user) || null } catch { return null }
    },
    twoStep: {
      level: (expectedSessionId) => guard(async (auth) => {
        if (expectedSessionId) {
          const { data, error } = await auth.getSession()
          if (error) return fail(error)
          if (sessionIdOf(data.session?.access_token) !== expectedSessionId) return fail({ code: 'session_not_found' })
        }
        const { data, error } = await auth.mfa.getAuthenticatorAssuranceLevel()
        if (error) return fail(error)
        const listed = await auth.mfa.listFactors()
        if (listed.error) return fail(listed.error)
        const factors = listed.data.all.filter((f) => f.status === 'verified')
          .map((f) => ({ id: f.id, type: f.factor_type, name: f.friendly_name || '', createdAt: f.created_at || null }))
        // The cached user can still list factors removed by a recovery code.
        return { ok: true, current: data.currentLevel, next: factors.length ? 'aal2' : data.currentLevel, factors, error: null }
      }),
      enrollCode: (name) => guard(async (auth) => {
        const { data, error } = await auth.mfa.enroll({ factorType: 'totp', friendlyName: name, issuer: 'Kalmex' })
        if (error) return fail(error)
        return { ok: true, factorId: data.id, secret: data.totp.secret, uri: data.totp.uri, qr: data.totp.qr_code, error: null }
      }),
      confirmCode: (factorId, code) => guard(async (auth) => {
        const { error } = await auth.mfa.challengeAndVerify({ factorId, code: String(code).replace(/\s+/g, '') })
        // ten wrong codes lock this way in for 15 minutes (the attempt hook answers 429): say so, not "wait a minute"
        if (error && Number(error.status || 0) === 429) return { ok: false, error: { code: 'code_locked', detail: error.message || '' } }
        return error ? fail(error) : { ok: true, error: null }
      }),
      // auth-js asks for a security key by default; Kalmex offers "a passkey on this device" (the
      // device's own authenticator: Windows Hello, Touch ID, the phone's screen lock), without attestation
      addPasskey: (name) => guard(async (auth) => {
        const { error } = await auth.mfa.webauthn.register({ friendlyName: name }, PASSKEY_CREATE)
        return error ? fail(error) : { ok: true, error: null }
      }),
      usePasskey: (factorId) => guard(async (auth) => {
        const { error } = await auth.mfa.webauthn.authenticate({ factorId }, PASSKEY_REQUEST)
        return error ? fail(error) : { ok: true, error: null }
      }),
      remove: (factorId) => guard(async (auth) => {
        const { error } = await auth.mfa.unenroll({ factorId })
        return error ? fail(error) : { ok: true, error: null }
      }),
      passkeysWork: () => typeof window !== 'undefined' && !!window.PublicKeyCredential &&
        !!(typeof navigator !== 'undefined' && navigator.credentials && navigator.credentials.create)
    },
    requestReset: ({ email }) => guard(async (auth) => {
      const { error } = await auth.resetPasswordForEmail(String(email).trim(), { redirectTo: `${site}/reset/new` })
      return error ? fail(error) : { ok: true, error: null }
    }),
    openResetLink: ({ tokenHash }) => guard(async (auth) => {
      const { data, error } = await verifyOnce(auth, tokenHash, 'recovery')
      if (error) return fail(error)
      return { ok: true, session: data.session, error: null }
    }),
    setNewPassword: ({ password, expectedSessionId }) => guard(async (auth) => {
      if (expectedSessionId) {
        const { data, error } = await auth.getSession()
        if (error) return fail(error)
        if (sessionIdOf(data.session?.access_token) !== expectedSessionId) return fail({ code: 'session_not_found' })
      }
      const { error } = await auth.updateUser({ password })
      return error ? fail(error) : { ok: true, error: null }
    }),
    async signOut() {
      // this session ends on the server as well (build S06: the backend and the database check the session
      // on every request, so a signed-out token reads nothing); the person's other devices stay signed in
      loggingOut = true
      try { await (await load()).signOut({ scope: 'local' }) } catch { /* the local session is cleared anyway */ } finally { loggingOut = false }
      return { ok: true }
    },
    async signOutEverywhere() {
      // every session of the person ends at once, this one too: the database refuses all
      // their tokens from that moment and the backend closes their open sockets within a second
      loggingOut = true
      try {
        const { error } = await (await load()).signOut({ scope: 'global' })
        return error ? fail(error) : { ok: true, error: null }
      } catch (e) { return fail(e) } finally { loggingOut = false }
    },
    async accessToken() {
      if (nothingStored()) return null
      const { data } = await (await load()).getSession()
      return data?.session?.access_token || null
    },
    async refresh() {
      if (nothingStored()) { tell(null, 'SIGNED_OUT'); return null }     // another tab signed out
      const asked = stored()
      try {
        const auth = await load()
        const { data, error } = await auth.refreshSession()
        if (data?.session) return data.session.access_token
        const now = stored()
        // another tab renewed it meanwhile (never another person's sign-in)
        if (now && now.refresh_token !== asked?.refresh_token) return now.user?.id === asked?.user?.id ? now.access_token : null
        // auth-js keeps a refused sign-in while its token still looks valid by the clock (up to an hour): it is over
        if (now && error?.name === 'AuthApiError') await auth.signOut({ scope: 'local' })
      } catch { /* no answer: nothing is decided */ }
      return null
    }
  }
}

function secondsFrom(body) {
  return Number.isSafeInteger(body.retry_after_seconds) && body.retry_after_seconds >= 0 ? body.retry_after_seconds : null
}

/** The client when no sign-in service is configured: every call says so plainly. */
function notConfigured() {
  const error = { code: 'not_configured', detail: '' }
  const no = async () => ({ ok: false, error })
  return {
    kind: 'not-configured',
    initialStatus: () => 'out',
    async getSession() { return { session: null, error } },
    onChange() { return () => {} },
    signUp: no, resendConfirmation: no, confirmEmail: no, confirmCode: no, signIn: no, requestReset: no, openResetLink: no, setNewPassword: no,
    signInWith: no, sendSignInLink: no, signOutEverywhere: no, async passwordStatus() { return null },
    async providers() { return { google: false, apple: false } },
    async user() { return null },
    twoStep: { level: no, enrollCode: no, confirmCode: no, addPasskey: no, usePasskey: no, remove: no, passkeysWork: () => false },
    async signOut() { return { ok: true } },
    async accessToken() { return null },
    async refresh() { return null }
  }
}
