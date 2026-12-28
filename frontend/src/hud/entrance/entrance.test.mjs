// The entrance sequence's logic: it plays once per log-in, its timeline runs in order within
// three to five seconds, the fold's hold always lets go, and a check line never shows "passed" for
// something that was not really checked.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  armEntrance, entranceArmed, finishEntrance, holdGuestRedirect, guestRedirectHeld, subscribeHold,
  TIMELINE, PARTS, HOLD, REDUCED_MS, entranceLetsThrough
} from './entrance.js'

const HERE = dirname(fileURLToPath(import.meta.url))

function memory() {
  const m = new Map()
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }
}

test('the entrance plays once per log-in, not on every page load', () => {
  const s = memory()
  assert.equal(entranceArmed(s), false, 'a page load without a log-in plays nothing')
  armEntrance(s)
  assert.equal(entranceArmed(s), true)
  assert.equal(entranceArmed(s), true, 'asking twice (React strict mode) does not use it up')
  finishEntrance(s)
  assert.equal(entranceArmed(s), false, 'after it played, a reload does not play it again')
  armEntrance(s)
  assert.equal(entranceArmed(s, Date.now() + 11 * 60 * 1000), false, 'a log-in left for ten minutes is stale')
})

test('blocked storage never stops the app', () => {
  const broken = { getItem() { throw new Error('blocked') }, setItem() { throw new Error('blocked') }, removeItem() { throw new Error('blocked') } }
  armEntrance(broken); finishEntrance(broken)
  assert.equal(entranceArmed(broken), false)
  assert.equal(entranceArmed(null), false)
})

test('the timeline runs in order, ends in three to five seconds, and the reduced version is a short fade', () => {
  const order = ['orb', 'core', 'frame', 'corners', 'bars', 'windows', 'verdict', 'end']
  for (let i = 1; i < order.length; i++) assert.ok(TIMELINE[order[i]] > TIMELINE[order[i - 1]], `${order[i]} after ${order[i - 1]}`)
  assert.ok(TIMELINE.end >= 3 && TIMELINE.end + HOLD.min / 1000 <= 5, 'about three to five seconds with the usual hold')
  assert.ok(TIMELINE.end + HOLD.max / 1000 <= 6, 'and under six on a slow first frame')
  assert.ok(REDUCED_MS <= 500)
  for (const p of PARTS) assert.ok(p in TIMELINE, p)
})

test('the fold holds the sign-in route only briefly, and always lets go', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let calls = 0
  const off = subscribeHold(() => { calls++ })
  holdGuestRedirect(true, 30)
  assert.equal(guestRedirectHeld(), true)
  t.mock.timers.tick(29)
  assert.equal(guestRedirectHeld(), true)
  t.mock.timers.tick(1)
  assert.equal(guestRedirectHeld(), false, 'the hold let go by itself')
  holdGuestRedirect(true); holdGuestRedirect(false)
  assert.equal(guestRedirectHeld(), false)
  off()
  assert.equal(calls, 4)
})

test('the entrance code imports no older module (old-code guard)', () => {
  for (const f of ['entrance.js', 'EntranceSequence.jsx', 'OrbGate.jsx']) {
    const src = readFileSync(join(HERE, f), 'utf8')
    for (const m of src.matchAll(/from\s+'([^']+)'/g)) {
      assert.ok(!/lib\/(checkStage|kalmexSound|orbScreen|glLoss|renderCalm|frontDesign)|ShaderBackground/.test(m[1]), `${f} imports ${m[1]}`)
    }
  }
})

test('the entrance delivers controls and chat input but swallows empty space', () => {
  const key = (k, o = {}) => entranceLetsThrough({ type: 'keydown', key: k, panelOpen: true, ...o })
  assert.equal(key('a', { onPage: true }), true, 'a letter typed on the page goes to the composer')
  assert.equal(key('a', { inPanel: true }), true, 'a key in the chat panel stays in the panel')
  assert.equal(key(' ', { control: true }), true)
  assert.equal(entranceLetsThrough({ type: 'pointerdown', control: true }), true)
  assert.equal(key('a'), false, 'a letter aimed at another part is swallowed')
  assert.equal(key('a', { onPage: true, panelOpen: false }), false, 'with no chat panel there is no composer to take it')
  assert.equal(key('Enter', { onPage: true }), false, 'a named key on the page is skipped and swallowed')
  assert.equal(entranceLetsThrough({ type: 'pointerdown', inPanel: true }), true, 'a press on the panel still acts')
  assert.equal(entranceLetsThrough({ type: 'pointerdown', onPage: true, panelOpen: true }), false, 'a press behind it does not')
  const src = readFileSync(join(HERE, 'EntranceSequence.jsx'), 'utf8')
  assert.match(src, /entranceLetsThrough\(/, 'the component asks the one rule')
  assert.doesNotMatch(src, /e\.key\?\.length === 1/, 'no second copy of the rule in the component')
})

test('the entrance lets through every part of the chat a person types into: the panel and the typing box beside it', () => {
  // 23 Nov: the typing box sits beside the chat panel, not inside it; a rule that named only the panel swallowed every
  // key and click aimed at the box during a first visit's entrance, so the first words were lost
  const seq = readFileSync(join(HERE, 'EntranceSequence.jsx'), 'utf8')
  const m = seq.match(/inPanel:\s*!!aimed\?\.closest\?\.\('([^']+)'\)/)
  assert.ok(m, 'the entrance names the chat parts it lets through')
  const parts = m[1].split(',').map(s => s.trim())
  for (const hud of ['chat-panel', 'composer']) assert.ok(parts.includes(`[data-hud="${hud}"]`), `the entrance lets ${hud} through`)
  const screen = readFileSync(join(HERE, '..', 'chat2', 'ChatScreen.jsx'), 'utf8')
  for (const hud of ['chat-panel', 'composer']) assert.ok(screen.includes(`data-hud="${hud}"`), `the chat screen still marks its ${hud}`)
})
