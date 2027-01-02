// The app's version check: which app this is, what the server says, and that no answer never
// blocks anyone.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { appVersion, checkAppVersion, decide } from './appVersion.js'

test('the page names itself from its build', () => {
  assert.equal(appVersion({ VITE_KALMEX_APP_VERSION: ' 2026.10.23 ' }), '2026.10.23')
  assert.equal(appVersion({}), '')
})

test('only a clear update_required shows the update screen', () => {
  assert.equal(decide({ status: 'update_required' }), 'update')
  assert.equal(decide({ error: 'app_update_required' }), 'update')
  for (const a of [null, undefined, 'update_required', {}, { status: 'ok' }, { status: 'update_available' }, { status: 'unknown' }]) {
    assert.equal(decide(a), 'go')
  }
})

test('the check asks the server with the app header and reads its answer', async () => {
  const seen = []
  const fetcher = async (url, opts) => {
    seen.push({ url, opts })
    return { ok: true, status: 200, json: async () => ({ status: 'update_required', minimum_version: '1.2.0' }) }
  }
  const r = await checkAppVersion({ fetcher, base: 'https://api.kalmex.test', version: '1.0.0' })
  assert.equal(r.status, 'update_required')
  assert.equal(r.version, '1.0.0')
  assert.equal(seen[0].url, 'https://api.kalmex.test/app/version-check?platform=web&version=1.0.0')
  assert.equal(seen[0].opts.headers['X-Kalmex-App'], 'web/1.0.0')
  // the gate's own 426 answer reads the same
  const r426 = await checkAppVersion({ fetcher: async () => ({ ok: false, status: 426, json: async () => ({ error: 'app_update_required' }) }),
    base: '', version: '1.0' })
  assert.equal(decide(r426), 'update')
})

test('no answer never blocks: offline, server errors, junk, no version', async (t) => {
  const version = '1.0.0'
  const cases = [
    async () => { throw new TypeError('Failed to fetch') },
    async () => ({ ok: false, status: 500, json: async () => ({ status: 'update_required' }) }),
    async () => ({ ok: true, status: 200, json: async () => { throw new SyntaxError('html') } }),
    async () => ({ ok: true, status: 200, json: async () => 'update_required' }),
    async () => null,
  ]
  for (const fetcher of cases) assert.equal(decide(await checkAppVersion({ fetcher, base: '', version })), 'go')
  let asked = false
  assert.equal(await checkAppVersion({ fetcher: async () => { asked = true }, base: '', version: '' }), null)
  assert.equal(asked, false)
  // a server that never answers is given up on
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let aborts = 0
  const hang = (url, opts) => new Promise((_, reject) => opts.signal.addEventListener('abort', () => {
    aborts++
    reject(new Error('aborted'))
  }))
  const pending = checkAppVersion({ fetcher: hang, base: '', version, timeoutMs: 50 })
  t.mock.timers.tick(49)
  assert.equal(aborts, 0)
  t.mock.timers.tick(1)
  assert.equal(aborts, 1)
  assert.equal(await pending, null)
})
