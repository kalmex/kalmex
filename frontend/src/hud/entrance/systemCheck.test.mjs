import test from 'node:test'
import assert from 'node:assert/strict'
import { CHECKS, checkRows, allGreen, loadSystemCheck, shouldOpenSystemCheck } from './systemCheck.js'

test('only a recorded failure opens System check after sign-in', () => {
  for (const key of [...CHECKS, 'key.openai', 'background.GOOGLE_OAUTH_CLIENT_ID']) {
    for (const state of ['ok', 'failed', 'not_tested']) {
      const rows = checkRows([{ key, state, action: 'connections' }])
      assert.equal(allGreen(rows), state === 'ok')
      assert.equal(shouldOpenSystemCheck(rows), state === 'failed')
    }
  }
})
test('untested lines prevent a green verdict but do not open the window', () => {
  const rows = checkRows([{ key: 'ai_keys', state: 'not_tested' }, { key: 'worker', state: 'ok' }])
  assert.equal(allGreen(rows), false)
  assert.equal(shouldOpenSystemCheck(rows), false)
})
test('empty, malformed and unrecognized results never close', () => {
  for (const data of [null, {}, [], [{ key: 'orb', state: 'ok' }], [{ key: 'brain', state: 'green' }]]) {
    assert.equal(allGreen(checkRows(data)), false)
    assert.equal(shouldOpenSystemCheck(checkRows(data)), false)
  }
})
test('a stalled request times out without recording a failed check', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let request
  const backend = {
    json(_path, options) {
      request = options.signal
      return new Promise(() => {})
    },
  }
  const done = loadSystemCheck(backend, { signal: new AbortController().signal })
  t.mock.timers.tick(4500)
  assert.equal(shouldOpenSystemCheck(await done), false)
  assert.equal(request.aborted, true)
})
test('server strings and arbitrary fix links never reach the screen', () => {
  const rows = checkRows([{ key: 'brain', state: 'failed', action: 'https://invalid.example',
    detail: 'private-canary', providers: ['google', 'private-canary'] }])
  assert.equal(rows[0].fix, 'service')
  assert.equal(JSON.stringify(rows).includes('private-canary'), false)
})

test('only known reasons from a failed connection reach the screen', () => {
  const reasons = ['provider_unavailable', 'private-canary']
  const rows = checkRows([
    { key: 'connections', state: 'failed', reasons },
    { key: 'brain', state: 'failed', reasons },
  ])
  assert.deepEqual(rows[0].reasons, ['provider_unavailable'])
  assert.equal(rows[1].reasons, undefined)
  assert.equal(checkRows([{ key: 'connections', state: 'ok', reasons }])[0].reasons, undefined)
})
test('a connections failure an owner must look at says only that, with no provider and no reason', () => {
  const [row] = checkRows([{ key: 'connections', state: 'failed', action: 'connections', code: 'owner_look' }])
  assert.equal(row.ownerLook, true)
  assert.deepEqual(row.providers, [])
  assert.equal(row.reasons, undefined)
  for (const other of [{ key: 'connections', state: 'ok', code: 'owner_look' }, { key: 'backup', state: 'failed', code: 'owner_look' }]) {
    assert.equal(checkRows([other])[0].ownerLook, undefined)
  }
})

test("the test site's own answer (15 Dec) is drawn whole, and its line of optional parts keeps the verdict green", () => {
  const ok = key => ({ key, state: 'ok', words: key, action: 'service' })
  const answer = [...['key.anthropic', 'brain', 'jobs', 'connections', 'spending', 'database', 'worker', 'web', 'web.google',
    'web.mail', 'background', 'background.google', 'background.mail'].map(ok),
  { key: 'backup', state: 'not_tested', code: 'source_missing' }, { key: 'update', state: 'not_tested', code: 'source_missing' },
  { key: 'optional', state: 'not_tested', words: 'Optional, not set up: Backup verification', code: 'optional' }]
  const rows = checkRows(answer)
  assert.equal(rows.length, 14)
  assert.equal(allGreen(rows), true)
  assert.equal(rows.at(-1).words, 'Optional, not set up: Backup verification')
})
test('a line the screen does not know hides no other line and never ends green', () => {
  const rows = checkRows([{ key: 'brain', state: 'failed', action: 'models' }, { key: 'new_check', state: 'ok' }])
  assert.deepEqual(rows.map(r => r.key), ['brain', 'service'])
  assert.equal(shouldOpenSystemCheck(rows), true)
  assert.equal(allGreen(checkRows([{ key: 'brain', state: 'ok' }, { key: 'new_check', state: 'ok' }])), false)
})

test('a tool the person added has its own line, working or not loaded', () => {
  const rows = checkRows([
    { key: 'database', state: 'ok' },
    { key: 'custom.public_holidays', state: 'ok', words: 'Your tool: public holidays' },
    { key: 'custom.broken_tool.py', state: 'failed', words: 'Your tool broken_tool.py was not loaded: SyntaxError' },
  ])
  assert.deepEqual(rows.map((r) => [r.key, r.state, r.words]), [
    ['database', 'pass', undefined],
    ['custom.public_holidays', 'pass', 'Your tool: public holidays'],
    ['custom.broken_tool.py', 'fail', 'Your tool broken_tool.py was not loaded: SyntaxError'],
  ])
})
