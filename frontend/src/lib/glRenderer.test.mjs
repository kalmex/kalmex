// The HUD reuses the stage's renderer check without making another WebGL context behind its draws.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createWaves } from '@kalmex/ui'
import { softwareWebGL } from './glLoss.js'

for (const software of [true, false]) test(`reuse stage renderer: software=${software}`, () => {
  const before = globalThis.document
  const doc = { documentElement: { setAttribute() {} }, createElement() { throw new Error('redundant WebGL probe') } }
  const gl = {
    getExtension: () => ({ UNMASKED_RENDERER_WEBGL: 1 }),
    getParameter: () => software ? 'SwiftShader' : 'hardware renderer',
    createShader: () => null,
  }
  globalThis.document = doc
  try {
    createWaves({ ownerDocument: doc, getContext: () => gl })
    assert.equal(softwareWebGL(), software)
    assert.equal(softwareWebGL(), software)
  } finally { globalThis.document = before }
})
