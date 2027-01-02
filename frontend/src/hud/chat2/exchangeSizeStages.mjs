import assert from 'node:assert/strict'
import { basename } from 'node:path'
import { after } from 'node:test'
import { sizeSweep, SIZE_GROUPS } from './exchangeBrowser.mjs'

const total = SIZE_GROUPS + 2
// One process may be given all six files: then they share one sweep. Started one by one, each file runs its own group
// of cases.
const inputs = new Set(process.argv.slice(1).map(file => basename(file)))
const shared = Array.from({ length: total }, (_, index) => `exchange.browser.sizes-${index + 1}.test.mjs`)
  .every(file => inputs.has(file))
const controller = new AbortController()
const sweep = shared ? sizeSweep({ signal: controller.signal }) : null
let next = 0

if (shared) after(() => sweep.return())

export async function checkSizeStage(index, signal) {
  if (!shared) {
    // A discovery or follow-up file run on its own uses the first group, which contains the
    // words and table cases that exercise the viewport readers and the plane sweep.
    const standalone = sizeSweep({ group: index < SIZE_GROUPS ? index : 0, signal })
    const problems = []
    let result
    do {
      result = await standalone.next()
      problems.push(...result.value)
    } while (!result.done)
    assert.deepEqual(problems, [])
    return
  }

  assert.equal(index, next, 'the shared size stages must run in file order')
  next++
  const abort = () => controller.abort(signal.reason)
  signal.addEventListener('abort', abort, { once: true })
  try {
    const { value, done } = await sweep.next()
    assert.equal(done, index === total - 1, 'all shared size stages must run')
    assert.deepEqual(value, [])
  } finally {
    signal.removeEventListener('abort', abort)
  }
}
