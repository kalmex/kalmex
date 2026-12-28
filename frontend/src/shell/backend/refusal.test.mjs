// The one way a refusal reaches a screen (lines and rules slice 1 and its fix): the shared selection makes a value of
// its own kind, from a code or the site's own lines, never from an error's words; the display parts draw only that
// value. Every screen's selection, for every way a request can fail, picks a registered line.
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { build } from 'esbuild'
import { fileURLToPath } from 'node:url'
import keys from './refusalKeys.json' with { type: 'json' }
import { isRefusal, refusal, refusalKey, refusalOf } from './refusal.js'

const bundled = await build({ entryPoints: [fileURLToPath(new URL('./backendClient.js', import.meta.url))],
  bundle: true, write: false, format: 'esm', platform: 'neutral', logLevel: 'error' })
const { createBackend } = await import('data:text/javascript;base64,' + Buffer.from(bundled.outputFiles[0].text).toString('base64'))

// The English words exactly as the app has them: every en.json the language registry merges, read from
// registry.js itself, so a words file the registry adds is never missed here.
const registryUrl = new URL('../i18n/registry.js', import.meta.url)
const en = Object.assign({}, ...[...readFileSync(registryUrl, 'utf8').matchAll(/^import \w+ from '([^']*\/en\.json)'/gm)]
  .map(([, file]) => JSON.parse(readFileSync(new URL(file, registryUrl)))))
const t = (key, vars) => {
  assert.ok(Object.hasOwn(en, key), 'no local words for ' + key)
  return String(en[key]).replace(/{{(\w+)}}/g, (m, k) => (vars && k in vars ? vars[k] : m))
}
const noText = { get message() { assert.fail('raw message read') }, get detail() { assert.fail('raw detail read') } }
const raw = 'external-value@example.test / a private test value'

async function transports() {
  const backend = (fetch) => createBackend({ base: 'http://localhost:1', fetch })
  const rejections = await Promise.all([
    backend(async () => Response.json({ code: 'recovery_code_invalid', detail: raw }, { status: 400 })).json('/test'),
    backend(async () => Response.json({ detail: raw }, { status: 500 })).json('/test'),
    backend(async () => { throw Object.assign(new Error(raw), { status: 0 }) }).json('/test'),
    backend(async () => new Response(null, { status: 500 })).json('/test'),
  ].map((promise) => promise.then(() => assert.fail('request accepted'), (error) => error)))
  return [...rejections.map((e) => ({ code: e.code, status: e.status })), { code: raw, status: 503 }, { code: '__proto__', status: 503 }]
}

// every literal fallback key named at a call of the shared selection, in every folder of the frontend
function sites() {
  const root = fileURLToPath(new URL('../../', import.meta.url))
  const out = []
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name)
      if (statSync(path).isDirectory()) { if (name !== 'node_modules') walk(path); continue }
      if (!/\.(js|jsx)$/.test(name) || /\.(test|spec)\./.test(name)) continue
      const js = readFileSync(path, 'utf8')
      for (const [, key] of js.matchAll(/\brefusalOf\([^\n]*?,\s*'([\w.]+)'/g)) out.push([path, key])
    }
  }
  walk(root)
  return out
}

test('every refusal site picks a registered line for a code, an uncoded body, a network error, an empty body and an unknown code', async () => {
  const incidents = await transports()
  const found = sites()
  assert.ok(found.length >= 60, 'refusal sites: ' + found.length)
  for (const [file, key] of found) {
    for (const incident of incidents) {
      const error = Object.create(noText)
      Object.assign(error, incident)
      const value = refusalOf(t, error, key)
      assert.ok(isRefusal(value), file)
      assert.equal(value.key, incident.code === 'recovery_code_invalid' ? keys[incident.code] : key, file)
      assert.doesNotMatch(value.text, /external-value|private test value/, file)
    }
  }
})

test('every registered code selects its local line without reading the error words', () => {
  for (const [code, key] of Object.entries(keys)) {
    const [source, name] = code.includes(':') ? code.split(':') : [undefined, code]
    const error = Object.create(noText)
    error.code = name
    const value = refusalOf(t, error, 'refusal.fallback.openBusiness', { source })
    assert.equal(value.key, refusalKey(name, source) || key)
    assert.equal(value.text, t(value.key))
  }
  // a sign-in code keeps its own line where a server code has the same name
  assert.equal(refusalOf(t, { code: 'rate_limited' }, 'auth.error.unknown', { source: 'auth' }).key, 'auth.error.rate_limited')
  assert.equal(refusalOf(t, { code: 'rate_limited' }, 'refusal.fallback.workspaceLoad').key, 'refusal.code.rate_limited')
  // a site's own lines for a code (every refusal carries one since fix round 2: no line by status), and the line's placeholders
  assert.equal(refusalOf(t, { code: 'rate_limited' }, 'auth.error.unknown', { source: 'auth', codes: { rate_limited: 'auth.login.locked' } }).key, 'auth.login.locked')
  assert.equal(refusalOf(t, { status: 403, code: 'role_required' }, 'ws.ops.loadFailed', { codes: { role_required: 'ws.ops.notAllowed' } }).key, 'ws.ops.notAllowed')
  assert.equal(refusalOf(t, { status: 404 }, 'ws.ops.loadFailed', { codes: { role_required: 'ws.ops.notAllowed' } }).key, 'ws.ops.loadFailed')
  const unavailable = refusalOf(t, Object.assign(Object.create(noText), { code: 'model_unavailable' }), 'ws.ai.failed')
  assert.equal(unavailable.key, 'ws.ai.unavailable')
  assert.match(unavailable.text, /Choose another model/)
  assert.match(refusalOf(t, { code: 'provider_unavailable' }, 'ws.conn.failed', {
    source: 'connection', codes: { provider_unavailable: 'ws.conn.revokeUnreachable' }, vars: { provider: 'Google' },
  }).text, /^Google could not be reached,/)
})

test('a refusal is a value of its own kind: only the shared selection makes one, and it passes through unchanged', () => {
  const made = refusal(t, 'sec.confirm.enterRecovery')
  assert.ok(isRefusal(made))
  assert.equal(refusalOf(t, made, 'auth.error.unknown'), made)
  assert.ok(Object.isFrozen(made))
  for (const fake of ['Enter an unused recovery code.', { key: 'sec.confirm.enterRecovery', text: 'x' }, { ...made }, null, undefined]) {
    assert.equal(isRefusal(fake), false)
  }
})

// CHECK-S1 Medium: after a refused recovery code the field kept the code in clear text. The field is masked while it
// is typed and emptied on the refusal (the browser journey refusal_screens.mjs checks every refusal screen for it too).
test('a refused recovery code does not stay on the screen', () => {
  const screen = readFileSync(new URL('../screens/TwoStep.jsx', import.meta.url), 'utf8')
  const field = screen.split('\n').find((line) => line.includes('name="recovery-code"'))
  assert.ok(field && /type="password"/.test(field), 'the recovery field is masked')
  const spare = screen.slice(screen.indexOf('async function useSpare'), screen.indexOf('return (', screen.indexOf('async function useSpare')))
  assert.match(spare, /finally \{\s*setSpare\(''\)/, 'the code is emptied on every outcome, a refusal included')
})
