// Feature flags in the web app: one request for everyone, kept for a minute, and off whenever
// the answer is missing or broken.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createFlagClient, parseFlags, stateOf, TTL_MS } from './flagClient.js'

function response(body, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => (typeof body === 'function' ? body() : body) }
}

function harness(answers) {
  let clock = 1000
  const calls = []
  const client = createFlagClient({
    fetchFlags: async () => {
      calls.push(clock)
      const next = answers.length > 1 ? answers.shift() : answers[0]
      if (next instanceof Error) throw next
      return next
    },
    now: () => clock,
  })
  return { client, calls, tick: (ms) => { clock += ms } }
}

test('the answer is read leniently: only on and coming soon count, anything else is off', () => {
  assert.deepEqual(parseFlags({ flags: { new_inbox: 'on', voice: 'coming_soon', old: 'off', Bad: 'on', x: true } }),
    { new_inbox: 'on', voice: 'coming_soon' })
  for (const junk of [null, undefined, 'x', [], { flags: [] }, { flags: 'on' }, { nope: {} }]) {
    assert.deepEqual(parseFlags(junk), {})
  }
  const flags = { a_flag: 'on', b_flag: 'coming_soon' }
  assert.equal(stateOf(flags, 'a_flag'), 'on')
  assert.equal(stateOf(flags, 'b_flag'), 'coming_soon')
  assert.equal(stateOf(flags, 'missing'), 'off')
  assert.equal(stateOf(null, 'a_flag'), 'off')
  assert.equal(stateOf(flags, 'toString'), 'off')
})

test('every screen asking at once shares one request, and the copy is kept for a minute', async () => {
  const { client, calls, tick } = harness([response({ flags: { new_inbox: 'on' } })])
  const seen = []
  client.subscribe(() => seen.push(client.current()))
  const all = await Promise.all([client.load(), client.load(), client.load()])
  assert.equal(calls.length, 1)
  assert.deepEqual(all[0], { new_inbox: 'on' })
  assert.equal(client.snapshot().ready, true)
  tick(TTL_MS - 1)
  await client.load()
  assert.equal(calls.length, 1)
  tick(2)
  await client.load()
  assert.equal(calls.length, 2)
  await client.load({ force: true })
  assert.equal(calls.length, 3)
  assert.ok(seen.length >= 1)
})

test('no answer, an error answer or a broken answer: every flag is off, nothing throws', async () => {
  for (const answer of [new Error('offline'), response({}, 500), response({}, 401), response(() => { throw new SyntaxError('not json') }), null]) {
    const { client } = harness([answer])
    const flags = await client.load()
    assert.deepEqual(flags, {})
    assert.equal(stateOf(flags, 'new_inbox'), 'off')
    assert.equal(client.snapshot().ready, true)
    assert.equal(client.snapshot().ok, false)
  }
})

test('a failed refresh keeps the last good copy of the same person', async () => {
  const { client, tick } = harness([response({ flags: { new_inbox: 'on' } }), new Error('offline')])
  await client.load({ scope: 'person-a' })
  tick(TTL_MS + 1)
  const flags = await client.load({ scope: 'person-a' })
  assert.deepEqual(flags, { new_inbox: 'on' })
  assert.equal(client.snapshot().ok, false)
})

test('another person or workspace never sees the previous one\'s flags', async () => {
  let release
  const slow = new Promise((r) => { release = r })
  const answers = [slow, response({ flags: { b_only: 'on' } })]
  const client = createFlagClient({ fetchFlags: () => answers.shift(), now: () => 0 })
  const first = client.load({ scope: 'person-a' })
  const second = client.load({ scope: 'person-b' })
  release(response({ flags: { a_only: 'on' } }))
  await first
  await second
  assert.deepEqual(client.current(), { b_only: 'on' })      // A's late answer was dropped
  client.reset()
  assert.deepEqual(client.current(), {})
  assert.equal(client.snapshot().ready, false)
})
