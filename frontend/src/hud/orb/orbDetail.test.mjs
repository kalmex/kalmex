import assert from 'node:assert/strict'
import test from 'node:test'
import { DETAIL, judge } from './orbDetail.js'

// Each observation is two seconds of visible frames.
function run(state, fps, windows) {
  for (let i = 0; i < windows; i++) state = judge(state, 1 / fps)
  return state
}

test('20 slow seconds keep a pixel per CSS pixel, then fast frames restore the full orb', () => {
  let state = { level: 0 }
  for (let i = 0; i < 10; i++) {
    state = run(state, 10, 1)
    const { dpr } = DETAIL[state.level]
    assert.ok((Array.isArray(dpr) ? dpr[0] : dpr) >= 1, 'never stretch a small canvas')
  }
  assert.ok(state.level > 0)
  assert.equal(run(state, 60, 10).level, 0)
})

test('a level that fails repeatedly takes longer to retry but never needs a reload', () => {
  let state = { level: 0 }
  const waits = []
  for (let trial = 0; trial < 3; trial++) {
    state = run(state, 10, 1)
    assert.equal(state.level, 1)
    let waited = 0
    while (state.level !== 0 && waited < 30) {
      state = run(state, 60, 1)
      waited++
    }
    assert.equal(state.level, 0)
    waits.push(waited)
  }
  assert.ok(waits[0] < waits[1] && waits[1] < waits[2])

  // Once the full orb runs smoothly, an unrelated later slowdown starts fresh.
  state = run(state, 30, waits[0])
  state = run(state, 10, 1)
  assert.equal(run(state, 30, waits[0]).level, 0)
})
