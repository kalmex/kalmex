import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { runInNewContext } from 'node:vm'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'

const hooks = {
  'AuthProvider.jsx': 'export const useAuth = () => ({ auth, session })',
  'WorkspaceProvider.jsx': 'export const useWorkspace = () => workspace',
  'index.js': 'export const enabledLanguages = () => [{ code: "en", native: "English" }]; export const languageOf = () => null; export const saveLanguage = () => {}',
  'react-i18next': 'export const useTranslation = () => ({ t, i18n: { language: "en" } })',
  'react-router-dom': 'export const useNavigate = () => navigate; export const Outlet = () => null',
}
const bundle = await build({
  entryPoints: [fileURLToPath(new URL('./ResetNew.jsx', import.meta.url))],
  bundle: true,
  write: false,
  format: 'cjs',
  platform: 'node',
  jsx: 'automatic',
  loader: { '.css': 'empty' },
  external: ['react', 'react/jsx-runtime', 'react-dom'],
  plugins: [{
    name: 'reset-screen-test-hooks',
    setup(builder) {
      builder.onResolve({ filter: /AuthProvider\.jsx$|WorkspaceProvider\.jsx$|i18n\/index\.js$|^react-i18next$|^react-router-dom$/ },
        ({ path }) => ({ path: path.split('/').pop(), namespace: 'test-hook' }))
      builder.onLoad({ filter: /.*/, namespace: 'test-hook' }, ({ path }) => ({ contents: hooks[path] }))
    },
  }],
})
const words = JSON.parse(readFileSync(new URL('../i18n/locales/en.json', import.meta.url)))
const word = (key) => words[key] || key
const ok = { ok: true }
const ended = { ok: false, error: { code: 'session_missing' } }
const shortLine = words['auth.validate.passwordLength']
const passwordTitle = words['auth.newPassword.title']
const fixtureSession = { access_token: 'mock.' + Buffer.from(JSON.stringify({ session_id: 'reset-session' })).toString('base64url') + '.mock' }

async function mountReset(t, { mfa = true, validLink = true, levelError = false, passkey = false } = {}) {
  const calls = []
  const used = new Set()
  const factors = mfa ? [{ id: 'auth-app', type: passkey ? 'webauthn' : 'totp' }] : []
  let current = 'aal1'
  const auth = {
    async openResetLink() {
      calls.push('open')
      return validLink ? { ...ok, session: fixtureSession } : { ok: false, error: { code: 'link_expired' } }
    },
    twoStep: {
      async level(id) {
        assert.equal(id, 'reset-session')
        calls.push('level')
        if (levelError) { levelError = false; return { ok: false, error: { code: 'service_down' } } }
        return { ...ok, current, next: factors.length ? 'aal2' : current, factors: [...factors] }
      },
      async confirmCode(id, code) {
        assert.equal(id, 'auth-app')
        calls.push('code')
        if (code !== '876543') return { ok: false, error: { code: 'wrong_code', detail: 'internal diagnostic' } }
        current = 'aal2'
        return ok
      },
      async usePasskey() {
        calls.push('passkey')
        current = 'aal2'
        return ok
      },
    },
    async setNewPassword({ password, expectedSessionId }) {
      calls.push('save')
      assert.equal(expectedSessionId, 'reset-session')
      assert.equal(password, 'long password')
      return factors.length && current !== 'aal2' ? ended : ok
    },
  }
  const workspace = {
    retry() { calls.push('workspace') },
    client: {
      async recover(code) {
        calls.push('recover')
        if (code !== 'sample-spare' || used.has(code)) throw Object.assign(new Error('internal diagnostic'), { code: 'recovery_code_invalid' })
        used.add(code)
        factors.length = 0
      },
    },
  }
  const module = { exports: {} }
  const location = new URL('http://localhost/reset/new?token_hash=fixture')
  runInNewContext(bundle.outputFiles[0].text, {
    module, exports: module.exports, require: createRequire(import.meta.url),
    auth, workspace, session: fixtureSession, t: word, URLSearchParams, atob, location,
    history: { replaceState: (_, __, path) => { location.href = new URL(path, location).href } },
    navigate: (path) => calls.push(path), setTimeout, clearTimeout,
  })
  let view
  await act(async () => { view = create(React.createElement(module.exports.default)) })
  t.after(async () => { await act(async () => view.unmount()) })
  const input = (name) => view.root.findAllByType('input').find((node) => node.props.name === name)
  const submit = () => act(async () => view.root.findByType('form').props.onSubmit({ preventDefault() {} }))
  const fill = (name, value) => act(async () => input(name).props.onChange({ target: { value } }))
  const printed = (node) => typeof node === 'string' ? node : node.children.map(printed).join('')
  const click = (key) => act(async () => {
    const button = view.root.findAllByType('button').find((node) => printed(node) === word(key))
    assert.ok(button, word(key))
    await button.props.onClick({ preventDefault() {} })
  })
  const text = () => JSON.stringify(view.toJSON())
  return { calls, used, location, input, submit, fill, click, text }
}

test('a two-step reset shows the authenticator before password, then saves and enters the workspace', async (t) => {
  const screen = await mountReset(t)
  assert.ok(screen.input('one-time-code'), 'the authenticator step must precede the password')
  assert.ok(!screen.input('password'))
  assert.deepEqual(screen.calls, ['open', 'level'])
  assert.equal(screen.location.search, '')
  await screen.fill('one-time-code', '876543')
  assert.ok(screen.text().includes(passwordTitle))
  await screen.fill('password', 'long password')
  await screen.submit()
  assert.deepEqual(screen.calls, ['open', 'level', 'code', 'level', 'save', 'workspace', '/'])
})

test('a recovery code is accepted through the recovery endpoint and allows a reset at aal1 after factors are removed', async (t) => {
  const screen = await mountReset(t)
  await screen.click('auth.newPassword.useRecovery')
  assert.equal(screen.input('recovery-code').props.type, 'password')
  await screen.fill('recovery-code', 'invalid')
  await screen.submit()
  assert.ok(screen.text().includes(words['refusal.code.recovery_code_invalid']))
  assert.ok(!screen.text().includes('internal diagnostic'))
  assert.equal(screen.input('recovery-code').props.value, '')
  await screen.fill('recovery-code', 'sample-spare')
  await screen.submit()
  assert.ok(screen.used.has('sample-spare'))
  assert.ok(screen.input('password'))
  await screen.fill('password', 'long password')
  await screen.submit()
  assert.deepEqual(screen.calls, ['open', 'level', 'recover', 'recover', 'level', 'save', 'workspace', '/'])
})

test('a wrong code gives a retry in the same recovery session', async (t) => {
  const screen = await mountReset(t)
  await screen.fill('one-time-code', '123456')
  assert.ok(screen.text().includes(words['auth.error.wrong_code']))
  assert.ok(!screen.text().includes('internal diagnostic'))
  assert.ok(!screen.input('password'))
  assert.equal(screen.input('one-time-code').props.value, '')
  await screen.fill('one-time-code', '876543')
  assert.ok(screen.input('password'))
  assert.deepEqual(screen.calls, ['open', 'level', 'code', 'code', 'level'])
})

test('a one-step reset asks for the password directly and clears the length refusal at twelve characters', async (t) => {
  const screen = await mountReset(t, { mfa: false })
  assert.ok(screen.input('password'))
  assert.ok(!screen.input('one-time-code'))
  await screen.fill('password', '12345678901')
  await screen.submit()
  assert.ok(screen.text().includes(shortLine))
  await screen.fill('password', '123456789012')
  assert.ok(!screen.text().includes(shortLine))
  assert.ok(!screen.text().includes(words['auth.hint.password']))
  assert.ok(screen.text().includes(words['auth.newPassword.lengthMet']))
  assert.deepEqual(screen.calls, ['open', 'level'])
  await screen.fill('password', 'long password')
  await screen.submit()
  assert.deepEqual(screen.calls, ['open', 'level', 'save', 'workspace', '/'])
})

test('a failed assurance read never exposes the password and can retry without using the link again', async (t) => {
  const screen = await mountReset(t, { levelError: true })
  assert.ok(!screen.input('password'))
  assert.ok(screen.text().includes(words['auth.error.service_down']))
  await screen.click('auth.tryAgain')
  assert.ok(screen.input('one-time-code'))
  assert.deepEqual(screen.calls, ['open', 'level', 'level'])
})

test('a passkey-only account can complete the same reset challenge with its passkey', async (t) => {
  const screen = await mountReset(t, { passkey: true })
  assert.ok(!screen.input('password'))
  await screen.click('sec.confirm.passkey')
  assert.ok(screen.input('password'))
  assert.deepEqual(screen.calls, ['open', 'level', 'passkey', 'level'])
})

test('an expired link offers another reset and never asks for credentials', async (t) => {
  const screen = await mountReset(t, { validLink: false })
  assert.ok(!screen.input('password'))
  assert.ok(!screen.input('one-time-code'))
  await screen.click('auth.newPassword.again')
  assert.deepEqual(screen.calls, ['open', '/reset'])
})
