import test from 'node:test'
import assert from 'node:assert/strict'
import { referenceEnabled } from './referenceGate.js'

test('reference requires the development flag and the exact developer address', () => {
  assert.equal(referenceEnabled({DEV:true,VITE_KALMEX_KIT_REFERENCE:'1'}, '/dev/kit'), true)
  for (const DEV of [false, undefined]) for (const flag of ['1', '0', undefined]) {
    assert.equal(referenceEnabled({DEV,VITE_KALMEX_KIT_REFERENCE:flag}, '/dev/kit'), false)
  }
  assert.equal(referenceEnabled({DEV:true}, '/dev/kit'), false)
  assert.equal(referenceEnabled({DEV:true,VITE_KALMEX_KIT_REFERENCE:'1'}, '/'), false)
})
