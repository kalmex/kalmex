// S10.33 point 8g: a key is green only when a real call worked.
import test from 'node:test'
import assert from 'node:assert/strict'
import { keyWord, KEY_LOOK } from './keyWord.js'

test('grey when not set, moving while testing, green only for a tested key', () => {
  assert.equal(keyWord({ held: false }), 'notSet')
  assert.equal(keyWord({ held: true, testing: true }), 'testing')
  assert.equal(keyWord({ held: true, server: { state: 'ok', checked_at: '2026-12-15T10:00:00Z' } }), 'ok')
  assert.equal(KEY_LOOK.ok, 'done')
})

test('saved alone is never green: no word, untested or unreachable is amber', () => {
  for (const server of [null, undefined, { state: 'untested' }, { state: 'unreachable' }, { state: 'banana' }]) {
    const word = keyWord({ held: true, server })
    assert.notEqual(KEY_LOOK[word], 'done', String(word))
    assert.equal(KEY_LOOK[word], 'paused')
  }
})

test('a refused key is red with its reason', () => {
  for (const state of ['rejected', 'no_credit', 'not_allowed']) assert.equal(KEY_LOOK[keyWord({ held: true, server: { state } })], 'failed')
})
