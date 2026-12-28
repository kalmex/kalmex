import test from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync } from 'node:fs'
import { STARTS, walkPartition } from './outgoing.walk.mjs'

export const partition = walkPartition(import.meta.url, (...args) => test(...args), ['message', 'retry', 'stop', 'decide'], 'new')

if (!new URL(import.meta.url).searchParams.has('coverage')) test('walk partitions cover each start of every kind exactly once', async () => {
  const directory = new URL('.', import.meta.url)
  const files = readdirSync(directory).filter(file => /^outgoing\.walk(?:\.[^.]+)*\.test\.mjs$/.test(file))
  const starts = Object.fromEntries(Object.keys(STARTS).map(kind => [kind, []]))
  for (const file of files) {
    const { partition: { kinds, start } } = await import(new URL(`${file}?coverage`, directory))
    for (const kind of kinds) {
      assert.ok(Object.hasOwn(starts, kind), `unknown walk kind: ${kind} in ${file}`)
      starts[kind].push(start)
    }
  }
  for (const [kind, expected] of Object.entries(STARTS)) {
    assert.deepEqual(starts[kind].sort(), [...expected].sort(), `wrong walk partitions for ${kind}`)
  }
})
