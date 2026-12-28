import test from 'node:test'
import assert from 'node:assert/strict'
import { factText } from './factText.js'

test('a fact names its subject once, and a whole sentence stands alone', () => {
  assert.equal(factText({ label: "Dog's name", value: 'Rex' }), "Dog's name: Rex")
  assert.equal(factText({ label: "Dog's name", value: 'Your dog is called Rex.' }, ' '), 'Your dog is called Rex.')
  assert.equal(factText({ label: 'Dog', value: 'The dog is Rex' }), 'The dog is Rex')
  assert.equal(factText({ label: 'Company', value: 'Reed Ltd.' }), 'Company: Reed Ltd.')
})
