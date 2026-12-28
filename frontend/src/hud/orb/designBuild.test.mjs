import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { orbPhase } from './orbPhase.js'
import { observeReplay } from './replaySignal.js'
import { signalFromChat } from './chatSignal.js'
import { initialState, reduce, columnRows } from '../chat2/requestState.js'
import { ev, received, words } from '../chat2/eventFakes.mjs'   // the one contract-valid fake
import { lightGeometry, beatAt, particlePhase, PHASES } from './orbVisual.js'
import { greeting } from '../greeting.js'
const en = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url)))
const t = (key, args = {}) => { assert.ok(en[key], key); return en[key].replace(/{{(\w+)}}/g, (_, k) => args[k]) }
for (const [phase, activity, chat] of [
  ['idle', {}, {}],
  ['writing', {}, { writing: true }], ['reading', { state: 'thinking' }, {}],
  ['waiting', {}, { approvalsOpen: 1 }], ['done', {}, { finishedAt: 1000 }],
]) test(`phase trigger: ${phase}`, () => assert.equal(orbPhase({ activity, chat, now: 1100 }).phase, phase))
test('priority and bounded reading ticks', () => {
  assert.equal(orbPhase({ chat: { reading: true, readingStep: 7 } }).step, '')
  assert.equal(orbPhase({ chat: { writing: true, approvalsOpen: 1 } }).phase, 'writing')
  assert.deepEqual(orbPhase({ chat: { reading: true, steps: 12, stepsDone: 10, readingStep: 'Fixture step' } }), { phase: 'reading', ticks: 8, lit: 8, step: 'Fixture step' })
})
test('done expires at 2.4 seconds and never accepts a future completion', () => {
  const chat = { finishedAt: 1000 }
  assert.equal(orbPhase({ chat, now: 3399 }).phase, 'done')
  assert.equal(orbPhase({ chat, now: 3400 }).phase, 'idle')
  assert.equal(orbPhase({ chat, now: 999 }).phase, 'idle')
})
const frames = [
  received(1, 'fake', 'Fixture'),
  ev(2, 'answer.committed', 'fake', { kind: 'answer', text: 'Fixture answer' }),
  ev(3, 'request.state', 'fake', { state: 'answered' }),
  words('fake', 0, 'Fixture answer', { legacy: true }),
]
test('the fixture is really applied: no frame ignored', () => {
  const state = frames.reduce((s, f) => reduce(s, f).state, initialState())
  assert.equal(state.ignored, 0)
  assert.equal(state.requests.fake.answer.text, 'Fixture answer')
})
test('replay never reads, writes or completes; live events do, without changing rendered rows', () => {
  const sequences = []
  for (const after of [3, 0]) {
    const observe = observeReplay(), rows = [], phases = []
    let state = initialState()
    observe(state, { type: 'ready', after }, 1000)
    for (const frame of frames) {
      state = reduce(state, frame).state
      const unchanged = JSON.stringify(state)
      observe(state, frame, 1000)
      assert.equal(JSON.stringify(state), unchanged)
      rows.push(columnRows(state))
      phases.push(orbPhase({ chat: signalFromChat(state), now: 1001 }).phase)
    }
    sequences.push(rows)
    assert.deepEqual(phases, after ? ['idle', 'idle', 'idle', 'idle'] : ['reading', 'idle', 'done', 'done'])
  }
  assert.deepEqual(sequences[0], sequences[1])
})
test('live streaming selects writing; history present at mount has no completion', () => {
  const observe = observeReplay()
  let state = reduce(initialState(), frames[0]).state
  assert.equal(orbPhase({ chat: signalFromChat(state) }).phase, 'idle')
  observe(state, { type: 'ready', after: 0 })
  const text = words('fake', 0, 'Fixture', { legacy: true })
  state = reduce(state, text).state; observe(state, text)
  assert.equal(orbPhase({ chat: signalFromChat(state) }).phase, 'writing')
})
test('duplicate live completion cannot restart the done interval', () => {
  const observe = observeReplay()
  let state = initialState()
  observe(state, {type:'ready',after:0}, 1000)
  for(const frame of frames) {state=reduce(state,frame).state;observe(state,frame,1000)}
  state=reduce(state,frames[2]).state; observe(state,frames[2],2000)
  assert.equal(signalFromChat(state).finishedAt,1000)
  assert.equal(orbPhase({chat:signalFromChat(state),now:3400}).phase,'idle')
})
test('geometry faces the orb and casts the shadow away', () => {
  const viewport = { width: 1000, height: 800 }, orb = { x: 500, y: 200 }
  const start = lightGeometry(orb, { x: 200, y: 150, width: 100, height: 100 }, viewport)
  const below = lightGeometry(orb, { x: 450, y: 400, width: 100, height: 100 }, viewport)
  const end = lightGeometry(orb, { x: 700, y: 150, width: 100, height: 100 }, viewport)
  assert.equal(start.angle, 90); assert.equal(below.angle, 0); assert.equal(end.angle, 270)
  assert.ok(start.sx < 0 && below.sy > 4 && end.sx > 0)
  assert.equal(start.near, 1 - 250 / 1050)
})
test('reduced motion fixes the waiting pulse', () => {
  assert.equal(beatAt(0, true), .5); assert.equal(beatAt(.6, true), .5)
  assert.equal(particlePhase('waiting', 0, true, {}).radius, particlePhase('waiting', .6, true, {}).radius)
  assert.notEqual(beatAt(0), beatAt(.6))
})
test('new particle, arc and light values match the approved phases', () => {
  const design={particleSpeakingSpeed:1.9}
  assert.deepEqual(particlePhase('reading',0,false,design),{radius:1,speed:1.7})
  assert.deepEqual(particlePhase('writing',0,false,design),{radius:1.05,speed:1.9})
  assert.deepEqual(particlePhase('waiting',.6,false,design),{radius:1,speed:.45})
  assert.ok(Math.abs(particlePhase('waiting',.6,true,design).radius-.93)<1e-12)
  assert.deepEqual(particlePhase('done',0,false,design),{radius:.78,speed:.6})
  assert.deepEqual(Object.keys(PHASES).sort(), ['done','reading','waiting','writing'])
})
test('a browser that cannot tell its zone (Etc/Unknown) still gets a greeting', context => {
  const Format = Intl.DateTimeFormat
  context.mock.method(Intl, 'DateTimeFormat', function(...args) {
    return args.length ? new Format(...args) : {resolvedOptions:()=>({timeZone:'Etc/Unknown'})}
  })
  const words = ['morning', 'afternoon', 'evening'].map(k => en[`hud.greeting.${k}`])
  assert.ok(words.includes(greeting(t, new Date('2026-11-17T12:00:00Z'))))
})
for (const [clock, expected] of [['04:59', 'evening'], ['05:00', 'morning'], ['11:59', 'morning'], ['12:00', 'afternoon'], ['17:59', 'afternoon'], ['18:00', 'evening']]) {
  test(`browser greeting at ${clock} with and without name`, context => {
    const Format = Intl.DateTimeFormat
    context.mock.method(Intl, 'DateTimeFormat', function(...args) {
      return args.length ? new Format(...args) : {resolvedOptions:()=>({timeZone:'America/New_York'})}
    })
    const date = new Date(`2026-11-17T${clock}:00-05:00`)
    for (const name of [undefined, '', ' ', 'Test']) {
      assert.equal(greeting(t, date, name), en[`hud.greeting.${expected}`] + (name?.trim() ? ', Test' : ''))
    }
  })
}
