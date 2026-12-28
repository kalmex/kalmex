// The sign-in contract, end to end without a browser: the app's auth client (authClient.js) against
// the local sign-in stand-in (scripts/local-auth.mjs), which speaks the Supabase Auth API. Sign up,
// confirm, log in, reset, expired and reused links, wrong password, offline and a service that is down.
import test, { before, after } from 'node:test'
import assert from 'node:assert/strict'
import { createAuthServer } from '../../../scripts/local-auth.mjs'
import { createAuthClient, signInCodeAt } from './authClient.js'

let server, url
const memory = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k) } }
// S87 login lock: password sign-in goes through the backend's /auth/password; here a stand-in passes it to the
// auth stand-in and answers in the backend's shape ({ error })
const gatewayFetch = async (target, init) => {
  if (String(target).endsWith('/auth/password')) {
    const response = await fetch(`${url}/auth/v1/token?grant_type=password`, init)
    if (!response.ok) {
      const problem = await response.json()
      return new Response(JSON.stringify({ error: problem.error_code || problem.code || 'invalid_credentials' }), { status: response.status })
    }
    return response
  }
  return fetch(target, init)
}
const client = (opts = {}) => createAuthClient({ url, backendUrl: url, fetch: gatewayFetch, key: 'local-dev-anon-key', siteUrl: 'http://app.test', storage: memory(), ...opts })
const outbox = async (email) => (await (await fetch(`${url}/__dev/outbox?email=${encodeURIComponent(email)}`)).json())
const tokenOf = (link) => new URL(link).searchParams.get('token_hash')
let n = 0
const email = () => `person${Date.now()}${n++}@example.com`

before(async () => {
  server = createAuthServer({ siteUrl: 'http://app.test' })
  const port = await server.listen(0)
  url = `http://127.0.0.1:${port}`
})
after(async () => { await server.close() })

test('sign up sends a confirmation link and gives no session before the email is confirmed', async () => {
  const auth = client(), who = email()
  const r = await auth.signUp({ email: who, password: 'correct horse 1', name: 'Dana', business: 'Dana Studio', country: 'DE', language: 'en' })
  assert.deepEqual(r, { ok: true, needsConfirmation: true, error: null })
  const mail = await outbox(who)
  assert.equal(mail.length, 1)
  assert.match(mail[0].link, /^http:\/\/app\.test\/confirm\?token_hash=[0-9a-f]+&type=signup$/)
  const early = await auth.signIn({ email: who, password: 'correct horse 1' })
  assert.equal(early.error.code, 'email_not_confirmed')
})

test('the code of the e-mail confirms too; a wrong one does not', async () => {
  const auth = client(), who = email()
  await auth.signUp({ email: who, password: 'correct horse 1', name: 'Dana', business: 'Dana Studio', country: 'IL', language: 'en' })
  const [mail] = await outbox(who)
  const wrong = await auth.confirmCode({ email: who, code: mail.code === '111111' ? '222222' : '111111' })
  assert.equal(wrong.error.code, 'link_expired')
  const r = await auth.confirmCode({ email: who, code: mail.code })
  assert.equal(r.session.user.email, who)
})

test('the link confirms once, signs the person in, and keeps what they gave at sign-up', async () => {
  const auth = client(), who = email()
  await auth.signUp({ email: who, password: 'correct horse 1', name: 'Dana', business: 'Dana Studio', country: 'IL', language: 'en' })
  const [mail] = await outbox(who)
  const r = await auth.confirmEmail({ tokenHash: tokenOf(mail.link), type: 'signup' })
  assert.equal(r.ok, true)
  assert.equal(r.session.user.email, who)
  assert.equal(r.session.user.user_metadata.business_name, 'Dana Studio')
  assert.equal(r.session.user.user_metadata.country, 'IL')
  const { session } = await auth.getSession()
  assert.equal(session.user.email, who)
  // the same link a second time (another browser): used up
  const again = await client().confirmEmail({ tokenHash: tokenOf(mail.link), type: 'signup' })
  assert.equal(again.error.code, 'link_expired')
})

test('wrong password: a clear code; right password: a session; log out clears it', async () => {
  const auth = client(), who = email()
  await auth.signUp({ email: who, password: 'correct horse 1', name: 'D', business: 'B', country: 'US', language: 'en' })
  await auth.confirmEmail({ tokenHash: tokenOf((await outbox(who))[0].link) })
  const fresh = client()
  assert.equal((await fresh.signIn({ email: who, password: 'wrong horse 1' })).error.code, 'wrong_password')
  assert.equal((await fresh.signIn({ email: 'nobody@example.com', password: 'whatever 12' })).error.code, 'wrong_password')
  const ok = await fresh.signIn({ email: who, password: 'correct horse 1' })
  assert.equal(ok.ok, true)
  assert.ok(await fresh.accessToken())
  await fresh.signOut()
  assert.equal((await fresh.getSession()).session, null)
})

test('a sign-in ended elsewhere is over here at the first refused renewal; no answer, a limit and a proxy page end nothing', async () => {
  const who = email(), storage = memory()
  let renewal = null
  const auth = client({ storage, fetch: (target, init) => (renewal && String(target).includes('grant_type=refresh_token') ? renewal() : gatewayFetch(target, init)) })
  await auth.signUp({ email: who, password: 'correct horse 1', name: 'Dana', business: 'Dana Studio', country: 'IL', language: 'en' })
  const [mail] = await outbox(who)
  await auth.confirmCode({ email: who, code: mail.code })
  const heard = []
  auth.onChange((session, event, ended) => heard.push([event, ended]))
  renewal = async () => new Response(JSON.stringify({ code: 400, error_code: 'refresh_token_not_found', msg: 'Invalid Refresh Token' }), { status: 400 })
  assert.equal(await auth.refresh(), null)
  assert.deepEqual(heard, [['SIGNED_OUT', true]], 'the access token still looks valid by the clock; the sign-in is over all the same')
  assert.equal(await auth.accessToken(), null)
  await auth.signIn({ email: who, password: 'correct horse 1' })
  heard.length = 0
  await auth.signOut()
  assert.deepEqual(heard, [['SIGNED_OUT', false]], 'Log out pressed here is not "ended"')
})

test('a renewal without a clear no keeps the sign-in, also when the access token has run out', { timeout: 200000 }, async () => {
  const answers = [() => { throw new TypeError('network') }, () => new Response('{}', { status: 500 }),
    () => new Response(JSON.stringify({ code: 429, error_code: 'over_request_rate_limit' }), { status: 429 }),
    () => new Response(JSON.stringify({ code: 409, error_code: 'conflict' }), { status: 409 }),
    () => new Response('<html>blocked</html>', { status: 403 })]
  await Promise.all(answers.map(async (answer) => {
    const who = email(), storage = memory()
    let away = false
    const auth = client({ storage, fetch: async (target, init) => (away && String(target).includes('grant_type=refresh_token') ? answer() : gatewayFetch(target, init)) })
    await auth.signUp({ email: who, password: 'correct horse 1', name: 'Dana', business: 'Dana Studio', country: 'IL', language: 'en' })
    const [mail] = await outbox(who)
    await auth.confirmCode({ email: who, code: mail.code })
    const heard = []
    auth.onChange((session, event) => heard.push(event))
    storage.setItem('kalmex-auth', JSON.stringify({ ...JSON.parse(storage.getItem('kalmex-auth')), expires_at: Math.floor(Date.now() / 1000) - 60 }))
    away = true
    assert.equal(await auth.refresh(), null)
    assert.equal((await auth.getSession()).away, true)
    assert.ok(storage.getItem('kalmex-auth'), 'still signed in')
    assert.deepEqual(heard.filter((e) => e === 'SIGNED_OUT'), [])
  }))
})

test('password reset: the link opens once, the new password works, the old one does not', async () => {
  const auth = client(), who = email()
  await auth.signUp({ email: who, password: 'first pass 1', name: 'D', business: 'B', country: 'US', language: 'en' })
  await auth.confirmEmail({ tokenHash: tokenOf((await outbox(who))[0].link) })
  const person = client()
  assert.deepEqual(await person.requestReset({ email: who }), { ok: true, error: null })
  const reset = (await outbox(who)).find((m) => m.type === 'recovery')
  assert.match(reset.link, /^http:\/\/app\.test\/reset\/new\?token_hash=/)
  const opened = await person.openResetLink({ tokenHash: tokenOf(reset.link) })
  assert.equal(opened.ok, true)
  assert.equal((await person.setNewPassword({ password: '12345678901' })).error.code, 'weak_password')
  assert.deepEqual(await person.setNewPassword({ password: 'second pass2' }), { ok: true, error: null })
  assert.equal((await client().signIn({ email: who, password: 'first pass 1' })).error.code, 'wrong_password')
  assert.equal((await client().signIn({ email: who, password: 'second pass2' })).ok, true)
  assert.equal((await client().openResetLink({ tokenHash: tokenOf(reset.link) })).error.code, 'link_expired')
})


test('reset assurance and the password update refuse a replaced session', async () => {
  const auth = client(), who = email()
  await auth.signUp({ email: who, password: 'first pass 1', name: 'D', business: 'B', country: 'US', language: 'en' })
  const [confirmation] = await outbox(who)
  await auth.confirmEmail({ tokenHash: tokenOf(confirmation.link) })
  await auth.requestReset({ email: who })
  const reset = (await outbox(who)).find((m) => m.type === 'recovery')
  const opened = await auth.openResetLink({ tokenHash: tokenOf(reset.link) })
  const id = JSON.parse(Buffer.from(opened.session.access_token.split('.')[1], 'base64url')).session_id

  assert.equal((await auth.twoStep.level(id)).ok, true)
  await auth.signOut()
  assert.equal((await auth.signIn({ email: who, password: 'first pass 1' })).ok, true)
  assert.equal((await auth.twoStep.level(id)).error.code, 'session_missing')
  assert.equal((await auth.setNewPassword({ password: 'second pass2', expectedSessionId: id })).error.code, 'session_missing')
  assert.equal((await client().signIn({ email: who, password: 'first pass 1' })).ok, true)
})

test('an expired reset link says so before anyone types a new password', async () => {
  const auth = client(), who = email()
  await auth.signUp({ email: who, password: 'first pass 1', name: 'D', business: 'B', country: 'US', language: 'en' })
  await auth.requestReset({ email: who })
  const reset = (await outbox(who)).find((m) => m.type === 'recovery')
  await fetch(`${url}/__dev/expire`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ email: who, type: 'recovery' }) })
  assert.equal((await client().openResetLink({ tokenHash: tokenOf(reset.link) })).error.code, 'link_expired')
})

test('nothing reveals who has an account: reset and sign-up answer the same for a known address', async () => {
  const who = email()
  await client().signUp({ email: who, password: 'correct horse 1', name: 'D', business: 'B', country: 'US', language: 'en' })
  assert.deepEqual(await client().requestReset({ email: 'stranger@example.com' }), { ok: true, error: null })
  const twice = await client().signUp({ email: who, password: 'other horse 2', name: 'X', business: 'Y', country: 'US', language: 'en' })
  assert.deepEqual(twice, { ok: true, needsConfirmation: true, error: null })
})

test('an e-mail sign-in link signs in once without the password; an unknown address gets the same answer', async () => {
  const auth = client(), who = email()
  await auth.signUp({ email: who, password: 'correct horse 1', name: 'D', business: 'B', country: 'US', language: 'en' })
  await auth.confirmEmail({ tokenHash: tokenOf((await outbox(who))[0].link) })
  const other = client()
  assert.deepEqual(await other.sendSignInLink({ email: who }), { ok: true, error: null })
  const link = (await outbox(who)).find((m) => m.type === 'email')
  assert.match(link.link, /^http:\/\/app\.test\/confirm\?token_hash=[0-9a-f]+&type=email$/)
  const r = await other.confirmEmail({ tokenHash: tokenOf(link.link), type: 'email' })
  assert.equal(r.ok, true)
  assert.equal(r.session.user.email, who)
  assert.equal((await client().confirmEmail({ tokenHash: tokenOf(link.link), type: 'email' })).error.code, 'link_expired')
  assert.deepEqual(await client().sendSignInLink({ email: 'stranger@example.com' }), { ok: true, error: null })
})

test('offline: the client says so instead of failing silently; a service that is down says that', async () => {
  const offline = client({ fetch: async () => { throw new TypeError('Failed to fetch') }, online: () => false })
  assert.equal((await offline.signUp({ email: email(), password: 'correct horse 1', name: 'D', business: 'B', country: 'US', language: 'en' })).error.code, 'offline')
  assert.equal((await offline.signIn({ email: 'a@b.example', password: 'x' })).error.code, 'offline')
  const down = createAuthClient({ url: 'http://127.0.0.1:9', key: 'k', siteUrl: 'http://app.test', storage: memory(), online: () => true })
  assert.equal((await down.signIn({ email: 'a@b.example', password: 'whatever 1' })).error.code, 'service_down')
})



test('a one-time code is taken for a sign-in only on the pages a sign-in leads back to', () => {
  for (const path of ['/auth/callback', '/auth/callback/', '/confirm', '/reset/new']) assert.ok(signInCodeAt(path), path)
  for (const path of ['/', '/chat', '/connections', '/connections/oauth/return', '/x/auth/callback', '/confirmed', '', undefined]) assert.ok(!signInCodeAt(path), String(path))
})

test('without a configured service every call answers "not configured"', async () => {
  const none = createAuthClient({})
  assert.equal(none.kind, 'not-configured')
  assert.equal((await none.signIn({ email: 'a@b.example', password: 'x' })).error.code, 'not_configured')
})

test('password sign-in goes through the backend route; a paused account reads as the lock, nothing else is sent', async () => {
  const sent = []
  const backend = async (target, init) => {
    sent.push([String(target), JSON.parse(init.body)])
    return new Response(JSON.stringify({ error: 'sign_in_paused' }), { status: 429 })
  }
  const auth = client({ backendUrl: 'http://backend.test/', fetch: backend })
  const r = await auth.signIn({ email: '  Person@Example.com ', password: 'right password 1' })
  assert.equal(r.ok, false)
  assert.equal(r.error.code, 'rate_limited')
  assert.deepEqual(sent, [['http://backend.test/auth/password', { email: 'Person@Example.com', password: 'right password 1' }]])
})

test('a route quota stays rate limited with Log in available', async () => {
  const backend = async () => new Response(
    '{"error":"rate_limited","retry_after_seconds":12}', { status: 429 })
  const r = await client({ backendUrl: 'http://backend.test', fetch: backend })
    .signIn({ email: 'a@b.example', password: 'x' })
  assert.equal(r.error.code, 'rate_limited')
  assert.equal(r.paused, undefined)
  assert.equal(r.retryAfterSeconds, undefined)
})

test('a backend or sign-in service that is down never reads as a wrong password', async () => {
  const answers = [
    [500, 'Internal Server Error', 'service_down'], [502, '<html>Bad gateway</html>', 'service_down'],
    [503, '{"error":"auth_unavailable"}', 'service_down'], [503, '{"error":"sign_in_unavailable"}', 'service_down'],
    [504, '', 'service_down'], [404, '{"detail":"Not Found"}', 'service_down'],
    [401, '{"error":"invalid_credentials"}', 'wrong_password'], [429, '{"error":"sign_in_paused"}', 'rate_limited']
  ]
  for (const [status, body, code] of answers) {
    const backend = async () => new Response(body, { status })
    const r = await client({ backendUrl: 'http://backend.test', fetch: backend }).signIn({ email: 'a@b.example', password: 'x' })
    assert.equal(r.error.code, code, `${status} ${body}`)
  }
})

test('sign-up enforces the same boundary as reset', async () => {
  const auth = client(), who = email()
  const submit = password => auth.signUp({ email: who, password, name: 'D', business: 'B' })
  assert.equal((await submit('12345678901')).error.code, 'weak_password')
  assert.equal((await submit('123456789012')).ok, true)
})

test('an existing short password still signs in', async () => {
  const { scryptSync } = await import('node:crypto')
  const auth = client(), who = email()
  await auth.signUp({ email: who, password: 'correct horse 1', name: 'D', business: 'B' })
  await auth.confirmEmail({ tokenHash: tokenOf((await outbox(who))[0].link) })
  const existing = [...server.state.users.values()].find(u => u.email === who)
  existing.hash = scryptSync('1234567890', existing.salt, 32).toString('hex')
  assert.equal((await client().signIn({ email: who, password: '1234567890' })).ok, true)
})
