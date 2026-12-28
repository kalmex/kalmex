// Account security in the web app: the device key, naming the device once per sign-in,
// the two-step gate before a business opens, the "this was not me" link, and the new sign-in errors.
// The screens themselves run in the browser journeys (tools/journeys/journeys.mjs).
import test from 'node:test'
import assert from 'node:assert/strict'
import { deviceKey, groupSecret, readAlertCode, registerDevice, sessionIdOf, twoStepStatus } from './accountSecurity.js'
import { toAuthError } from '../auth/authErrors.js'
import { createWorkspaceClient } from '../workspace/workspaceClient.js'

const memory = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) } }
const token = (claims) => `x.${Buffer.from(JSON.stringify(claims)).toString('base64url')}.y`

test('the device key is random, kept, and only the same browser gets the same one', () => {
  const a = memory(), b = memory()
  const k1 = deviceKey(a)
  assert.match(k1, /^[A-Za-z0-9_-]{43}$/)
  assert.equal(deviceKey(a), k1)
  assert.notEqual(deviceKey(b), k1)
})

test('the browser names itself once per sign-in session, in the body, never in the address', async () => {
  const calls = []
  const backend = { json: async (path, init) => { calls.push({ path, init }); return { known: false, first: true } } }
  const storage = memory(), session = memory()
  await registerDevice(backend, token({ session_id: 's1' }), { storage, session })
  await registerDevice(backend, token({ session_id: 's1' }), { storage, session })
  await registerDevice(backend, token({ session_id: 's2' }), { storage, session })
  assert.equal(calls.length, 2)
  assert.equal(calls[0].path, '/account/devices')
  assert.equal(calls[0].init.workspace, false)
  assert.equal(JSON.parse(calls[0].init.body).key, deviceKey(storage))
  assert.ok(!calls[0].path.includes(deviceKey(storage)))
  // a failure never stops the sign-in
  const broken = { json: async () => { throw new Error('down') } }
  assert.deepEqual(await registerDevice(broken, token({ session_id: 's3' }), { storage, session }), { failed: true })
  assert.equal(sessionIdOf('not a token'), null)
})

test('two-step comes before the business: setup for an owner who must, confirm for a later sign-in', async () => {
  assert.equal(twoStepStatus({ two_step: { state: 'setup' } }), 'setup')
  assert.equal(twoStepStatus({ two_step: { state: 'confirm' } }), 'confirm')
  assert.equal(twoStepStatus({ two_step: { state: 'ok' } }), null)
  assert.equal(twoStepStatus({}), null)
  const user = { id: 'p1', email: 'a@example.com', user_metadata: {} }
  const answers = {
    '/account/me': { person_id: 'p1', active: { id: 'w1', name: 'Shop', role: 'owner' },
      workspaces: [{ id: 'w1', name: 'Shop', role: 'owner' }], two_step: { state: 'setup', required_here: true } }
  }
  const backend = { json: async (path) => answers[path] }
  const r = await createWorkspaceClient({ backend, reload: () => {} }).load(user)
  assert.equal(r.status, 'two-step-setup')
  answers['/account/me'].two_step = { state: 'confirm' }
  assert.equal((await createWorkspaceClient({ backend, reload: () => {} }).load(user)).status, 'two-step-confirm')
  answers['/account/me'].two_step = { state: 'ok' }
  assert.equal((await createWorkspaceClient({ backend, reload: () => {} }).load(user)).status, 'ready')
})

test('the "this was not me" code comes from the fragment only, in its own shape', () => {
  const code = 'a'.repeat(43)
  assert.equal(readAlertCode(`#alert=${code}`), code)
  assert.equal(readAlertCode(`#x=1&alert=${code}`), code)
  assert.equal(readAlertCode('#alert=short'), null)
  assert.equal(readAlertCode(''), null)
  assert.equal(groupSecret('ABCDEFGHIJKL'), 'ABCD EFGH IJKL')
})

test('two-step, passkey, provider and leaked-password errors get their own sentences', () => {
  assert.equal(toAuthError({ code: 'mfa_verification_failed', message: 'Invalid TOTP code entered' }).code, 'wrong_code')
  assert.equal(toAuthError({ code: 'mfa_challenge_expired' }).code, 'code_expired')
  assert.equal(toAuthError({ name: 'WebAuthnError', code: 'ERROR_CEREMONY_ABORTED', message: 'cancelled' }).code, 'passkey_failed')
  assert.equal(toAuthError({ code: 'weak_password', reasons: ['pwned'], message: 'Password is known to be weak' }).code, 'leaked_password')
  assert.equal(toAuthError({ code: 'weak_password', reasons: ['length'], message: 'too short' }).code, 'weak_password')
  assert.equal(toAuthError({ code: 'insufficient_aal' }).code, 'two_step_needed')
  assert.equal(toAuthError({ status: 429, message: 'Too many sign-in attempts. Wait 15 minutes and try again.' }).code, 'rate_limited')
})
