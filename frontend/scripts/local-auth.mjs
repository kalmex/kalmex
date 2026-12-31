// Local sign-in stand-in for development and tests. It speaks the same Supabase Auth API the app uses
// in production (sign-up, confirm email, log in, an e-mail sign-in link, refresh, reset password, change
// password, log out), so
// the app runs and is tested locally without a cloud project. It is NOT Supabase Auth: users live in
// memory, mail is not sent but kept in an outbox that a developer or a test can read.
//
//   node scripts/local-auth.mjs              # http://127.0.0.1:54321 (the port Supabase uses locally)
//   LOCAL_AUTH_PORT=54400 node scripts/local-auth.mjs
//
// The same server also stands in for the backend's account and business API (scripts/local-backend.mjs),
// so the app's business gate and switcher run locally too.
//
// Dev-only extras (never part of the real API):
//   GET  /__dev/outbox?email=a@b.c   the mails "sent" to that address, newest last
//   POST /__dev/expire {email,type}  make that address's open links of a type ("signup" | "recovery") expire
//   POST /__dev/reset                forget every user, session and mail
//   GET  /__dev/health               { ok: true }
//
// Production never loads this file: the app talks to the URL in VITE_SUPABASE_URL.

import http from 'node:http'
import crypto from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { createAccountApi } from './local-backend.mjs'

const API_VERSION = '2024-01-01'
import MIN_PASSWORD from '../src/shell/auth/minimum.json' with { type: 'json' }

function b64url(input) {
  return Buffer.from(input).toString('base64').replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_')
}

export function signJwt(payload, secret) {
  const head = b64url(JSON.stringify({ alg: 'HS256', typ: 'JWT' }))
  const body = b64url(JSON.stringify(payload))
  const sig = crypto.createHmac('sha256', secret).update(`${head}.${body}`).digest('base64')
    .replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_')
  return `${head}.${body}.${sig}`
}

export function verifyJwt(token, secret) {
  const parts = String(token || '').split('.')
  if (parts.length !== 3) return null
  const expected = crypto.createHmac('sha256', secret).update(`${parts[0]}.${parts[1]}`).digest('base64')
    .replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_')
  const a = Buffer.from(expected), b = Buffer.from(parts[2])
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) return null
  try {
    const claims = JSON.parse(Buffer.from(parts[1].replace(/-/g, '+').replace(/_/g, '/'), 'base64').toString('utf8'))
    if (claims.exp && claims.exp * 1000 < Date.now()) return null
    return claims
  } catch { return null }
}

const hashPassword = (password, salt) => crypto.scryptSync(password, salt, 32).toString('hex')

/** Create the stand-in. Returns { server, state, listen(port), close() }. */
export function createAuthServer(options = {}) {
  const secret = options.secret || crypto.randomBytes(32).toString('hex')
  const linkTtl = Number(options.linkTtlSeconds ?? process.env.LOCAL_AUTH_LINK_TTL ?? 3600)
  const sessionTtl = Number(options.sessionTtlSeconds ?? 3600)
  const delayMs = Number(options.delayMs ?? process.env.LOCAL_AUTH_DELAY_MS ?? 0)
  const state = { users: new Map(), refresh: new Map(), links: new Map(), outbox: [], ended: new Set() }

  const publicUser = (u) => ({
    id: u.id, aud: 'authenticated', role: 'authenticated', email: u.email,
    email_confirmed_at: u.confirmedAt, confirmed_at: u.confirmedAt, confirmation_sent_at: u.confirmationSentAt,
    recovery_sent_at: u.recoverySentAt || null, last_sign_in_at: u.lastSignInAt || null,
    created_at: u.createdAt, updated_at: u.updatedAt,
    app_metadata: { provider: 'email', providers: ['email'] },
    user_metadata: { ...u.meta, email: u.email, email_verified: !!u.confirmedAt, sub: u.id },
    identities: [{ id: u.id, user_id: u.id, identity_id: u.identityId, provider: 'email', email: u.email,
      identity_data: { email: u.email, sub: u.id }, created_at: u.createdAt, updated_at: u.updatedAt }],
    is_anonymous: false
  })

  function session(u, sid = crypto.randomUUID()) {
    const now = Math.floor(Date.now() / 1000)
    const access = signJwt({ sub: u.id, email: u.email, role: 'authenticated', aud: 'authenticated', iat: now, exp: now + sessionTtl,
      user_metadata: u.meta, app_metadata: { provider: 'email' }, session_id: sid }, secret)
    const refresh = crypto.randomBytes(18).toString('hex')
    state.refresh.set(refresh, { userId: u.id, sid })
    u.lastSignInAt = new Date().toISOString()
    return { access_token: access, token_type: 'bearer', expires_in: sessionTtl, expires_at: now + sessionTtl,
      refresh_token: refresh, user: publicUser(u) }
  }

  function mail(u, type, redirectTo) {
    const token = crypto.randomBytes(24).toString('hex')
    const tokenHash = crypto.createHash('sha224').update(token).digest('hex')
    const code = String(crypto.randomInt(1e6)).padStart(6, '0')
    state.links.set(tokenHash, { userId: u.id, type, code, expiresAt: Date.now() + linkTtl * 1000, used: false })
    const base = redirectTo || (options.siteUrl || 'http://localhost:5173') + (type === 'recovery' ? '/reset/new' : '/confirm')
    const url = new URL(base)
    url.searchParams.set('token_hash', tokenHash)
    url.searchParams.set('type', type)
    state.outbox.push({ to: u.email, type, code, link: url.toString(), sentAt: new Date().toISOString() })
  }

  const send = (res, status, body, extra = {}) => {
    res.writeHead(status, { 'Content-Type': 'application/json', 'x-supabase-api-version': API_VERSION, ...extra })
    res.end(body === undefined ? '' : JSON.stringify(body))
  }
  const fail = (res, status, code, message) => send(res, status, { code, error_code: code, msg: message, message })

  const readBody = (req) => new Promise((resolve) => {
    let raw = ''
    req.on('data', (c) => { raw += c; if (raw.length > 1e6) req.destroy() })
    req.on('end', () => { try { resolve(raw ? JSON.parse(raw) : {}) } catch { resolve(null) } })
  })

  const bearer = (req) => {
    const h = req.headers.authorization || ''
    const m = h.match(/^Bearer\s+(.+)$/i)
    return m ? verifyJwt(m[1], secret) : null
  }

  // the person behind a backend request: a valid token of a session that has not been signed out
  const personOf = (req) => {
    const claims = bearer(req)
    if (!claims || state.ended.has(claims.session_id)) return null
    return state.users.get(claims.sub) || null
  }
  const account = createAccountApi({ personOf })

  const byEmail = (email) => [...state.users.values()].find((u) => u.email === String(email || '').trim().toLowerCase())

  async function handle(req, res) {
    const origin = req.headers.origin || '*'
    const cors = {
      'Access-Control-Allow-Origin': origin,
      'Access-Control-Allow-Credentials': 'true',
      'Access-Control-Allow-Headers': 'authorization, apikey, content-type, x-client-info, x-supabase-api-version, x-region, x-kalmex-workspace',
      'Access-Control-Allow-Methods': 'GET, POST, PUT, PATCH, DELETE, OPTIONS',
      'Access-Control-Expose-Headers': 'x-supabase-api-version',
      'Vary': 'Origin'
    }
    for (const [k, v] of Object.entries(cors)) res.setHeader(k, v)
    if (req.method === 'OPTIONS') { res.writeHead(204); res.end(); return }
    if (delayMs) await new Promise((r) => setTimeout(r, delayMs))

    const url = new URL(req.url, 'http://local')
    const path = url.pathname
    const redirectTo = url.searchParams.get('redirect_to') || undefined

    if (path === '/__dev/health') return send(res, 200, { ok: true })
    if (path === '/__dev/outbox' && req.method === 'GET') {
      const email = String(url.searchParams.get('email') || '').toLowerCase()
      return send(res, 200, state.outbox.filter((m) => !email || m.to === email))
    }
    if (path === '/__dev/reset' && req.method === 'POST') {
      state.users.clear(); state.refresh.clear(); state.links.clear(); state.outbox.length = 0; state.ended.clear(); account.reset()
      return send(res, 200, { ok: true })
    }
    if (path === '/__dev/expire' && req.method === 'POST') {
      const body = await readBody(req) || {}
      const u = byEmail(body.email)
      let n = 0
      if (u) for (const link of state.links.values()) if (link.userId === u.id && (!body.type || link.type === body.type)) { link.expiresAt = 0; n++ }
      return send(res, 200, { expired: n })
    }

    if (path === '/auth/v1/settings' && req.method === 'GET') {
      return send(res, 200, { external: { email: true }, disable_signup: false, mailer_autoconfirm: false })
    }

    if (path === '/auth/v1/signup' && req.method === 'POST') {
      const body = await readBody(req)
      if (!body) return fail(res, 400, 'bad_json', 'Could not read the request.')
      const email = String(body.email || '').trim().toLowerCase()
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return fail(res, 400, 'validation_failed', 'Unable to validate email address: invalid format')
      if (Array.from(String(body.password || '')).length < MIN_PASSWORD) {
        return send(res, 422, { code: 'weak_password', error_code: 'weak_password', msg: `Password should be at least ${MIN_PASSWORD} characters.`,
          weak_password: { reasons: ['length'] } })
      }
      const existing = byEmail(email)
      if (existing) {
        // Like Supabase with confirmations on: answer the same way, send nothing, reveal nothing.
        if (!existing.confirmedAt) mail(existing, 'signup', redirectTo)
        const fake = publicUser(existing)
        return send(res, 200, { ...fake, id: crypto.randomUUID(), identities: [] })
      }
      const now = new Date().toISOString()
      const salt = crypto.randomBytes(16).toString('hex')
      const u = { id: crypto.randomUUID(), identityId: crypto.randomUUID(), email, salt, hash: hashPassword(String(body.password), salt),
        meta: body.data && typeof body.data === 'object' ? body.data : {}, createdAt: now, updatedAt: now,
        confirmedAt: null, confirmationSentAt: now }
      state.users.set(u.id, u)
      mail(u, 'signup', redirectTo)
      return send(res, 200, publicUser(u))
    }

    if (path === '/auth/v1/verify' && req.method === 'POST') {
      const body = await readBody(req) || {}
      const asked = String(body.email || '').toLowerCase()
      const link = body.token_hash ? state.links.get(String(body.token_hash))
        : [...state.links.values()].reverse().find((l) => state.users.get(l.userId)?.email.toLowerCase() === asked && l.code === String(body.token || ''))
      // type "email" opens a sign-up confirmation or an e-mail sign-in link (as Supabase's does)
      const types = body.type === 'email' ? ['signup', 'email'] : [body.type]
      if (!link || link.used || !types.includes(link.type)) return fail(res, 403, 'otp_expired', 'Email link is invalid or has expired')
      if (link.expiresAt < Date.now()) return fail(res, 403, 'otp_expired', 'Email link is invalid or has expired')
      const u = state.users.get(link.userId)
      if (!u) return fail(res, 403, 'otp_expired', 'Email link is invalid or has expired')
      link.used = true
      if (!u.confirmedAt) u.confirmedAt = new Date().toISOString()
      return send(res, 200, session(u))
    }

    // the backend's own route for a password (backend/routers/security_login.py). It counts no wrong tries, so it never pauses an account
    if (path === '/auth/password' && req.method === 'POST') {
      const body = await readBody(req) || {}
      if (body.status_only) return send(res, 200, { retry_after_seconds: 0 })
      const u = byEmail(body.email)
      if (!u || hashPassword(String(body.password || ''), u.salt) !== u.hash) return send(res, 401, { error: 'invalid_credentials' })
      if (!u.confirmedAt) return send(res, 401, { error: 'email_not_confirmed' })
      return send(res, 200, session(u))
    }

    if (path === '/auth/v1/token' && req.method === 'POST') {
      const grant = url.searchParams.get('grant_type')
      const body = await readBody(req) || {}
      if (grant === 'refresh_token') {
        const held = state.refresh.get(String(body.refresh_token || ''))
        const u = held && !state.ended.has(held.sid) && state.users.get(held.userId)
        if (!u) return fail(res, 400, 'refresh_token_not_found', 'Invalid Refresh Token: Refresh Token Not Found')
        state.refresh.delete(String(body.refresh_token))
        return send(res, 200, session(u, held.sid))      // the same sign-in session, a new token
      }
      return fail(res, 400, 'unsupported_grant_type', 'Unsupported grant type')
    }

    if (path === '/auth/v1/user') {
      const claims = bearer(req)
      const u = claims && state.users.get(claims.sub)
      if (!u) return fail(res, 401, 'bad_jwt', 'invalid JWT: unable to parse or verify signature')
      if (req.method === 'GET') return send(res, 200, publicUser(u))
      if (req.method === 'PUT') {
        const body = await readBody(req) || {}
        if (body.password != null) {
          if (Array.from(String(body.password)).length < MIN_PASSWORD) {
            return send(res, 422, { code: 'weak_password', error_code: 'weak_password', msg: `Password should be at least ${MIN_PASSWORD} characters.`,
              weak_password: { reasons: ['length'] } })
          }
          u.salt = crypto.randomBytes(16).toString('hex')
          u.hash = hashPassword(String(body.password), u.salt)
        }
        if (body.data && typeof body.data === 'object') u.meta = { ...u.meta, ...body.data }
        u.updatedAt = new Date().toISOString()
        return send(res, 200, publicUser(u))
      }
    }

    if (path === '/auth/v1/resend' && req.method === 'POST') {
      const body = await readBody(req) || {}
      const u = byEmail(body.email)
      if (u && !u.confirmedAt && (body.type === 'signup' || body.type === 'email')) { u.confirmationSentAt = new Date().toISOString(); mail(u, 'signup', redirectTo) }
      return send(res, 200, {})
    }

    if (path === '/auth/v1/otp' && req.method === 'POST') {
      // an e-mail sign-in link for an existing, confirmed person (create_user false: no accounts made here)
      const body = await readBody(req) || {}
      const u = byEmail(body.email)
      if (!u) return fail(res, 422, 'otp_disabled', 'Signups not allowed for otp')
      if (u.confirmedAt) mail(u, 'email', redirectTo)
      return send(res, 200, {})
    }

    if (path === '/auth/v1/recover' && req.method === 'POST') {
      const body = await readBody(req) || {}
      const u = byEmail(body.email)
      if (u) { u.recoverySentAt = new Date().toISOString(); mail(u, 'recovery', redirectTo) }
      return send(res, 200, {})
    }

    if (path === '/auth/v1/logout' && req.method === 'POST') {
      // the session ends on the server: its token is refused from now on (as Supabase deletes the session)
      const claims = bearer(req)
      if (claims) state.ended.add(claims.session_id)
      res.writeHead(204); res.end(); return
    }

    if (options.extra && await options.extra(req, res, url, { personOf, send, fail, readBody, account })) return
    if (await account.handle(req, res, url)) return

    return fail(res, 404, 'not_found', 'Not found')
  }

  const server = http.createServer((req, res) => {
    handle(req, res).catch((e) => { try { fail(res, 500, 'unexpected_failure', String(e && e.message || e)) } catch { /* closed */ } })
  })
  server.keepAliveTimeout = 0      // never closes a quiet connection just as the next request is sent on it (ECONNRESET)
  return {
    server, state, secret, account,
    listen(port = 54321, host = '127.0.0.1') { return new Promise((r) => server.listen(port, host, () => r(server.address().port))) },
    close() { return new Promise((r) => server.close(() => r())) }
  }
}

const isMain = process.argv[1] && fileURLToPath(import.meta.url).toLowerCase() === process.argv[1].toLowerCase()
if (isMain) {
  const port = Number(process.env.LOCAL_AUTH_PORT || 54321)
  const auth = createAuthServer({ siteUrl: process.env.LOCAL_AUTH_SITE_URL })
  auth.listen(port).then((p) => console.log(`local sign-in stand-in on http://127.0.0.1:${p} (outbox: /__dev/outbox)`))
}
