import test from 'node:test'
import assert from 'node:assert/strict'
import { setupClient, CHOICES, noKeyHeld } from './setupClient.js'

test('loading and saving never check a provider; only Check calls the free endpoint', async () => {
  const calls = [], saved = []
  const client = setupClient({ json: async (...args) => { calls.push(args); return { status: 'ok' } } }, {
    connections: async () => ({ can_change: true, connections: [] }),
    saveConnections: async (values) => { saved.push(values); return {} }
  })
  assert.equal(await client.needed(), true)
  await client.save('anthropic', 'fake-key')
  assert.equal(calls.length, 0)
  assert.deepEqual(saved, [{ ANTHROPIC_API_KEY: 'fake-key' }])
  await client.check('anthropic', 'fake-key')
  assert.equal(calls.length, 1)
  assert.equal(calls[0][0], '/self-host/check-key')
  assert.equal(calls[0][1].method, 'POST')
})

test('existing keys and members do not reopen setup; malformed inputs never leave the client', async () => {
  for (const view of [{ can_change: false, connections: [] }, { can_change: true, connections: [{ name: 'ANTHROPIC_API_KEY', set: true }] }]) {
    assert.equal(await setupClient({}, { connections: async () => view }).needed(), false)
  }
  // a key of ANY of the three providers ends the setup
  for (const name of ['OPENAI_API_KEY', 'GOOGLE_API_KEY']) {
    const view = { can_change: true, connections: [{ name, set: true }] }
    assert.equal(await setupClient({}, { connections: async () => view }).needed(), false)
  }
  assert.equal(noKeyHeld({ connections: [{ name: 'GITHUB_TOKEN', set: true }, { name: 'OPENAI_API_KEY', set: false }] }), true)
  const client = setupClient({}, {})
  assert.throws(() => client.check('unknown', 'fake-key'))
  assert.throws(() => client.save('anthropic', ' '))
})

test('Save key checks first: a rejected or unreachable key is never saved, "save anyway" saves, every provider works', async () => {
  const saved = []
  const answer = { status: 'ok', state: 'ok' }      // the free check says `status`, the test call of the saved key says `state`
  const client = setupClient({ json: async () => answer }, { saveConnections: async (v) => { saved.push(v); return {} } })
  assert.deepEqual(CHOICES.map((c) => c.id), ['anthropic', 'openai', 'google', 'local'])   // the fourth: a model on this computer (E4)
  for (const [provider, name] of [['anthropic', 'ANTHROPIC_API_KEY'], ['openai', 'OPENAI_API_KEY'], ['google', 'GOOGLE_API_KEY']]) {
    answer.status = 'ok'
    assert.deepEqual(await client.saveChecked(provider, 'k'), { status: 'saved', tested: 'ok' })
    assert.deepEqual(saved.pop(), { [name]: 'k' })
  }
  answer.status = 'rejected'
  assert.deepEqual(await client.saveChecked('openai', 'bad'), { status: 'rejected' })
  answer.status = 'unavailable'
  assert.deepEqual(await client.saveChecked('google', 'k'), { status: 'unavailable' })
  assert.equal(saved.length, 0)
  assert.deepEqual(await client.saveChecked('google', 'k', { anyway: true }), { status: 'saved', tested: 'ok' })
  answer.state = 'no_credit'          // saved, but the real call says the account has no credit: never green
  assert.deepEqual(await client.saveChecked('openai', 'k', { anyway: true }), { status: 'saved', tested: 'no_credit' })
  answer.state = 'ok'
  assert.deepEqual(saved.slice(0, 1), [{ GOOGLE_API_KEY: 'k' }])
  saved.length = 0
  const down = setupClient({ json: async () => { throw new Error('network') } }, { saveConnections: async () => ({}) })
  assert.deepEqual(await down.saveChecked('openai', 'k'), { status: 'unavailable' })
})
