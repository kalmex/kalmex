import assert from 'node:assert/strict'
import { readOrbScreen } from './orbScreen.js'

const originalDocument = globalThis.document
try {
  for (const [width, expectedRadius] of [[310, 155], [372, 186]]) {
    globalThis.document = {
      querySelector: (selector) => selector === '[data-orb-ring]'
        ? { getBoundingClientRect: () => ({ left: 100, top: 80, width, height: width }) }
        : null,
    }
    const result = readOrbScreen()
    assert.deepEqual(result, { cx: 100 + width / 2, cy: 80 + width / 2, r: expectedRadius, source: 'ring' })
  }
} finally {
  globalThis.document = originalDocument
}

console.log('orb screen radius follows the visible ring')
