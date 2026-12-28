// One address, one read at a time (oneRead.js), and what the readers built on it promise: one state of the AI for the whole
// window, one word to the other tabs. Fakes only.
//
// Run:  node src/live/oneRead.test.mjs
import { test } from 'node:test'
import assert from 'node:assert/strict'
import React from 'react'
import { act, create } from 'react-test-renderer'
import { AGAIN_MS, oneRead, whenNextRunsOut } from './oneRead.js'
import { createWaitingRecord } from '../hud/work/waiting.js'
import { createWorkRecord } from '../hud/work/workRecord.js'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const settle = async () => { for (let i = 0; i < 10; i++) await Promise.resolve() }

test('the asks of one moment are one read; asked while it is out, exactly one more follows it, and none is lost', async () => {
  const out = []
  const ask = oneRead(() => new Promise((done, fail) => out.push({ done, fail })))
  ask(); ask(); const over = ask()
  await settle()
  assert.equal(out.length, 1)
  ask(); ask(); ask()
  await settle()
  assert.equal(out.length, 1, 'never two at once')
  out[0].fail(new Error('gone'))                       // a read that failed does not swallow the change after it
  await settle()
  assert.equal(out.length, 2)
  out[1].done()
  await over
  assert.equal(out.length, 2)
  ask(); await settle()
  assert.equal(out.length, 3, 'the next change reads again')
  out[2].done(); ask(); await settle()                 // asked in the very moment it ends
  assert.equal(out.length, 4)
  out[3].done()
})

test('a read that failed is asked again after a while, only while somebody shows the list, and not twice', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let reads = 0, wanted = true, good = false
  const ask = oneRead(async () => { reads++; return good }, { wanted: () => wanted })
  await ask()
  t.mock.timers.tick(AGAIN_MS - 1); await settle(); assert.equal(reads, 1)
  t.mock.timers.tick(1); await settle(); assert.equal(reads, 2, 'asked again by itself')
  await ask()                                          // a change came first: its read takes the place of the one that waited
  assert.equal(reads, 3); good = true
  t.mock.timers.tick(AGAIN_MS); await settle(); assert.equal(reads, 4)
  t.mock.timers.tick(AGAIN_MS * 3); await settle(); assert.equal(reads, 4, 'it was read: nothing more')
  good = false; wanted = false; await ask()
  t.mock.timers.tick(AGAIN_MS * 3); await settle(); assert.equal(reads, 5, 'nobody shows it')
})

test('one bad moment of the server hides no waiting card and no job, and both heal by themselves', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let down = false
  const gate = body => async () => { if (down) throw Object.assign(new Error('busy'), { status: 502 }); return body }
  const card = createWaitingRecord({ waiting: gate({ rows: [{ id: 'a' }], count: 1 }) })
  let job = 'running'
  const work = createWorkRecord({ items: async () => gate({ items: [{ id: 'j', state: job }] })() })
  card.subscribe(() => {}); work.subscribe(() => {})
  card.open(); work.open(); await settle()
  assert.equal(card.get().body.count, 1)
  down = true; job = 'done'; card.reread(); work.reread(); await settle()
  assert.equal(card.get().body.count, 1, 'the count stays'); assert.ok(card.get().error); assert.ok(work.get().stale)
  down = false; t.mock.timers.tick(AGAIN_MS); await settle()
  assert.equal(card.get().error, null); assert.ok(!work.get().stale); assert.equal(work.get().got.items[0].state, 'done')
})

test('a list is read again when the next item of it runs out, not before and not for what never does', t => {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: Date.parse('2026-12-25T18:00:00Z') })
  let read = 0
  whenNextRunsOut(['2026-12-25T19:00:00Z', '2026-12-25T18:10:00Z'], () => { read++ })
  whenNextRunsOut([], () => { read += 100 })
  whenNextRunsOut([undefined], () => { read += 100 })
  whenNextRunsOut(['2026-12-25T18:01:00Z'], () => { read += 100 })()
  t.mock.timers.tick(10 * 60000)
  assert.equal(read, 0)
  t.mock.timers.tick(1000)
  assert.equal(read, 1)
  whenNextRunsOut(['2026-12-25T18:05:00Z'], () => { read++ })      // over by this clock, still listed by the server's
  t.mock.timers.tick(29000)
  assert.equal(read, 1)
  t.mock.timers.tick(1000)
  assert.equal(read, 2)
})

function browser(t) {
  const events = new EventTarget()
  const stored = []
  const before = { window: globalThis.window, localStorage: globalThis.localStorage }
  Object.assign(globalThis, { window: events, localStorage: { setItem: (key, value) => stored.push([key, value]) } })
  t.after(() => { for (const [k, v] of Object.entries(before)) { if (v === undefined) delete globalThis[k]; else globalThis[k] = v } })
  return { stored, tell: name => events.dispatchEvent(new Event(name)),
    otherTab: key => events.dispatchEvent(Object.assign(new Event('storage'), { key })) }
}

test('what the person did in one tab is told by its name to this tab and the others', async t => {
  const { stored, otherTab } = browser(t)
  const { onAnyTab, tellOtherTabs, tellTabs } = await import('../lib/tabs.js')
  let heard = 0
  const off = onAnyTab('kalmex-result-read', () => { heard++ })
  tellTabs('kalmex-result-read')
  assert.equal(heard, 1)
  tellOtherTabs('kalmex-result-read')
  assert.equal(heard, 1, 'this tab shows it already')
  assert.equal(stored.length, 2)
  otherTab(stored[0][0])
  otherTab('kalmex.told.something-else')
  assert.equal(heard, 2)
  off()
  tellTabs('kalmex-result-read'); otherTab(stored[0][0])
  assert.equal(heard, 2)
})

test('every screen of the window shares one state of the AI: read once, again only when it changed, polled only while a check runs', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { tell } = browser(t)
  const { announceAiChange, readAiAgain, useAiState } = await import('../shell/workspace/aiState.js')
  let answer = { state: 'works', check: null }
  let reads = 0
  const backend = { json: async path => { assert.equal(path, '/ai/state'); reads++; if (!answer) throw { status: 503 }; return answer } }
  const Screen = ({ fresh }) => React.createElement('i', null, useAiState(backend, 'w1', { fresh })?.state || '')
  const step = fn => act(async () => { fn(); await settle() })
  let ui
  await step(() => { ui = create(React.createElement('div', null, React.createElement(Screen), React.createElement(Screen))) })
  assert.equal(reads, 1)
  assert.deepEqual(ui.root.findAllByType('i').map(n => n.children.join()), ['works', 'works'])
  await step(() => t.mock.timers.tick(10 * 60000))
  await step(() => { tell('focus'); tell('visibilitychange') })
  assert.equal(reads, 1, 'time and a glance change nothing')
  await step(() => ui.update(React.createElement('div', null, React.createElement(Screen, { key: 'new' }))))
  assert.equal(reads, 1, 'another screen shows what is known')
  answer = { state: 'no_credit' }
  await step(readAiAgain)
  assert.equal(ui.root.findByType('i').children.join(), 'no_credit')
  await step(announceAiChange)
  assert.equal(reads, 3)
  answer = { state: 'works', check: { state: 'running' } }
  await step(readAiAgain)
  await step(() => t.mock.timers.tick(3000))
  answer = { state: 'works', check: { state: 'done' } }
  await step(() => t.mock.timers.tick(3000))
  await step(() => t.mock.timers.tick(60000))
  assert.equal(reads, 6, 'while the check runs every 3 s, then no more')
  answer = null
  await step(readAiAgain)
  assert.equal(ui.root.findByType('i').children.join(), 'works', 'a read that failed keeps the last word')
  answer = { state: 'key_rejected' }
  await step(() => t.mock.timers.tick(20000))
  assert.equal(ui.root.findByType('i').children.join(), 'key_rejected', 'and is tried again')
  await step(() => ui.update(React.createElement('div')))
  await step(readAiAgain)
  assert.equal(reads, 8, 'nobody shows it')
  await step(() => ui.update(React.createElement('div', null, React.createElement(Screen))))
  assert.equal(reads, 9, 'the change is read when it is shown again')
  await step(() => ui.update(React.createElement('div', null, React.createElement(Screen, { key: 'models', fresh: true }))))
  assert.equal(reads, 10, 'the place where it is changed reads it when it opens')
  await act(async () => ui.unmount())
})
