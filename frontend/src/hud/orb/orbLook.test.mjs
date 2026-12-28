// The orb's look (fix round 1 of DESIGN-BUILD): one word source for the ring word and the status line, the new
// ring's values from the chat-orb mock, the light's values per state, and "needs you" clearing after a decision.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { buildSync } from 'esbuild'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { ORB_WORDS, orbWord, ringWord } from './orbWords.js'
import { orbPhase } from './orbPhase.js'
import { signalFromChat } from './chatSignal.js'
import { observeReplay } from './replaySignal.js'
import { initialState, reduce } from '../chat2/requestState.js'
import { ev, received } from '../chat2/eventFakes.mjs'   // the one contract-valid fake

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const en = JSON.parse(read('../../shell/i18n/locales/en.json'))
const t = key => { assert.ok(key in en, key); return en[key] }
const PHASES = ['idle', 'reading', 'writing', 'waiting', 'done']
const KIT = '../../../../packages/kalmex-ui/src/'

test('one word source: the status line and the ring word name the same state, in every state', () => {
  assert.deepEqual(Object.keys(ORB_WORDS).sort(), [...PHASES].sort())
  for (const phase of PHASES) {
    const orb = orbPhase({ chat: { writing: phase === 'writing', reading: phase === 'reading', approvalsOpen: phase === 'waiting' ? 1 : 0,
        finishedAt: phase === 'done' ? 1000 : 0 }, now: 1100 })
    assert.equal(orb.phase, phase)
    assert.ok(en[ORB_WORDS[phase]], phase)
    assert.equal(ringWord(t, orb), orbWord(t, orb), phase)
  }
  assert.equal(orbWord(t, { phase: 'waiting' }), 'NEEDS YOU')
  const reading = orbPhase({ chat: { reading: true, readingStep: ' Reading the sales ledger ' } })
  assert.equal(orbWord(t, reading), 'Reading the sales ledger')
  assert.equal(ringWord(t, reading), 'Reading the sales ledger')
})

test('one word source: home and chat read the same word; the status line has no words of its own', () => {
  const hud = read('../HudScreen.jsx'), bar = read('./OrbStatusBar.jsx')
  assert.match(hud, /<OrbStatusBar state=\{orbPhase\.phase\} label=\{orbWord\(t, orbPhase\)\}/)
  assert.match(hud, /<KalmexOrb state=\{orbPhase\.phase\}[^>]*word=\{chatOpen \? ringWord\(t, orbPhase\) : undefined\}/)
  assert.doesNotMatch(bar, /hud\.state\./, 'the status line takes its word from orbWords.js')
  assert.doesNotMatch(hud, /<KalmexOrb state=\{orbState\}|<OrbStatusBar state=\{orbState\}/)
})

// the CSS rule body for one selector, as declarations
function rule(css, selector) {
  const at = css.indexOf(selector + ' {')
  assert.ok(at >= 0, selector)
  const body = css.slice(at + selector.length + 2, css.indexOf('}', at))
  return Object.fromEntries(body.split(';').map(d => d.trim()).filter(Boolean).map(d => [d.slice(0, d.indexOf(':')).trim(), d.slice(d.indexOf(':') + 1).trim()]))
}

test('the light per state: the mock\'s energy, pulse top and colour (glass.css)', () => {
  const css = read(KIT + 'glass.css')
  const want = { idle: [.45, .45, 'cyan'], reading: [.7, .7],
    writing: [1.125, 1.25], waiting: [.9, 1.25, 'gold'], done: [.6, .6, 'green'] }
  for (const [phase, [e, peak, colour]] of Object.entries(want)) {
    const r = rule(css, phase === 'idle' ? '[data-k-light]' : `[data-k-light="${phase}"]`)
    assert.equal(Number(r['--k-orb-e']), e, phase)
    assert.equal(Number(r['--k-orb-e-peak']), peak, phase)
    if (colour) assert.equal(r['--k-glass-light'], `var(--k-light-${colour})`, phase)
  }
  const tokens = read(KIT + 'tokens.css')
  for (const [name, rgb] of [['cyan', '31,212,255'], ['gold', '255,180,71'], ['green', '71,230,181']]) assert.match(tokens, new RegExp(`--k-light-${name}: ${rgb};`))
  // the pulse: 2.4 s a beat (1.2 s each way), a sine; still at .5 with reduced motion
  assert.match(rule(css, '[data-k-light="waiting"] .k-glass::after').animation, /^k-glass-beat 1\.2s cubic-bezier\(\.37, 0, \.63, 1\) -\.6s infinite alternate$/)
  assert.equal(rule(css, '[data-k-light="waiting"] .k-glass::after').opacity, '.5')
  assert.equal(rule(css, '[data-k-light="waiting"] .k-glass--gold')['--k-light-focus'], '.45')
  assert.equal(rule(css, '[data-k-light="idle"] .k-glass--input')['--k-light-focus'], '.2')
})

test('the voice flicker keyframes follow |sin(t / 130 ms) * sin(t / 370 ms)| over one exact loop', () => {
  const css = read(KIT + 'glass-voice.css'), glass = read(KIT + 'glass.css')
  const loop = Number(glass.match(/k-glass-voice ([\d.]+)s linear infinite/)[1]) * 1000
  assert.ok(Math.abs(loop - 37 * 130 * Math.PI) < 1, 'both waves repeat after 37 * 130 * pi ms')
  const frames = [...css.matchAll(/([\d.]+)%\{opacity:([\d.]+)\}/g)].map(m => [Number(m[1]) / 100 * loop, Number(m[2])])
  assert.ok(frames.length > 200)
  for (const [ms, value] of frames) assert.ok(Math.abs(value - Math.abs(Math.sin(ms / 130) * Math.sin(ms / 370))) < .003, `${ms} ms`)
})

test('the new ring: the mock\'s values in reading, writing, needs you and done (orb-phase.css)', () => {
  const css = read(KIT + 'orb-phase.css')
  assert.equal(rule(css, '.k-orb-phase[data-phase="reading"]')['--k-orb-arc'], '.33')
  assert.equal(rule(css, '.k-orb-phase[data-phase="writing"]')['--k-orb-arc'], '.75')
  assert.equal(rule(css, '.k-orb-phase[data-phase="done"]')['--k-orb-arc'], '1')
  assert.equal(rule(css, '.k-orb-phase[data-phase="waiting"]')['--k-orb-pulse'], '1')
  assert.match(rule(css, '.k-orb-phase[data-phase="waiting"]').animation, /^k-orb-wave 1\.2s cubic-bezier\(\.37, 0, \.63, 1\) -\.6s infinite alternate$/)
  assert.equal(rule(css, '.k-orb-reading').animation, 'k-orb-read 4.32s linear infinite')
  assert.equal(rule(css, '.k-orb-halo')['stroke-width'], 'calc((1.2 + var(--k-orb-beat) * 2.5) * var(--k-orb-u))')
  assert.equal(rule(css, '.k-orb-halo')['stroke-opacity'], 'calc(.10 + var(--k-orb-beat) * .45)')
  assert.equal(rule(css, '.k-orb-base')['stroke-width'], 'calc((var(--k-orb-base) + var(--k-orb-beat) * 1.5) * var(--k-orb-u))')
  const base = rule(css, '.k-orb-phase')
  assert.equal(base['--k-orb-base'], '2.5'); assert.equal(base['--k-orb-arc-w'], '3'); assert.equal(base['--k-orb-tick-r'], '4px')
  assert.match(rule(css, '.k-orb-today[data-hidden]').opacity, /^0$/)
})

function ringModule() {
  const out = buildSync({ entryPoints: [new URL('./OrbPhaseRing.jsx', import.meta.url).pathname.replace(/^\/(\w:)/, '$1')],
    bundle: true, format: 'cjs', platform: 'node', external: ['react'], write: false, jsx: 'automatic', logLevel: 'silent' })
  const module = { exports: {} }
  new Function('require', 'module', 'exports', out.outputFiles[0].text)(createRequire(import.meta.url), module, module.exports)
  return module.exports
}

test('the new ring draws the mock\'s halos, gold ring and arc at the mock\'s pixels for the ring size', () => {
  const { OrbPhaseRing, ringUnit } = ringModule()
  const R = 155, u = ringUnit(R)
  assert.ok(Math.abs(R * .78 - 121) < 1, 'docked at scale .78 the ring is the mock\'s 121 px, so u is 1 on screen')
  const html = renderToStaticMarkup(createElement('svg', null, createElement(OrbPhaseRing, { phase: 'reading', ticks: 3, lit: 2, radius: R })))
  const circles = [...html.matchAll(/<circle([^>]*)>/g)].map(m => m[1])
  const r = cls => Number(circles.find(c => c.includes(`class="${cls}"`)).match(/ r="([\d.]+)"/)[1])
  assert.ok(Math.abs(r('k-orb-halo') - (R + 16 * u)) < 1e-9)
  assert.ok(Math.abs(r('k-orb-halo-outer') - (R + 34 * u)) < 1e-9)
  assert.equal(r('k-orb-base'), R)
  assert.match(html, /pathLength="1"[^>]*transform="rotate\(-90\)"/)
  assert.match(html, /data-new="true"/)
  assert.equal((html.match(/class="k-orb-tick"/g) || []).length, 3)
  assert.equal((html.match(/data-lit="true"/g) || []).length, 2)
  assert.match(html, /stdDeviation="([\d.]+)"/)
  assert.ok(Math.abs(Number(html.match(/stdDeviation="([\d.]+)"/)[1]) - 4 * u) < 1e-9)
  const idle = renderToStaticMarkup(createElement('svg', null, createElement(OrbPhaseRing, { phase: 'idle', ticks: 0, lit: 0, radius: R })))
  assert.doesNotMatch(idle, /data-new/)
})

for (const decision of ['approved', 'rejected', 'expired']) test(`needs you clears after an approval is ${decision}`, () => {
  const observe = observeReplay()
  let state = initialState()
  const step = frame => { state = reduce(state, frame).state; observe(state, frame, 1000) }
  observe(state, { type: 'ready', after: 0 }, 1000)
  step(received(1, 'fake', 'Fixture'))
  step(ev(2, 'answer.committed', 'fake', { kind: 'answer', text: 'Fixture answer' }))
  step(ev(3, 'approval.opened', 'fake', { approval_id: 'fake-approval', title: 'Fixture' }))
  assert.equal(signalFromChat(state).approvalsOpen, 1)
  assert.equal(orbPhase({ chat: signalFromChat(state), now: 5000 }).phase, 'waiting')
  step(ev(4, 'approval.decided', 'fake', { approval_id: 'fake-approval', state: decision }))
  assert.equal(state.ignored, 0, 'every fixture event is really applied')
  assert.equal(signalFromChat(state).approvalsOpen, 0)
  assert.equal(orbPhase({ chat: signalFromChat(state), now: 5000 }).phase, 'idle')
})

test('a waiting question does not light needs you (approvals only, as today)', () => {
  assert.equal(orbPhase({ chat: { approvalsOpen: 0, questions: 1 } }).phase, 'idle')
})

test('nothing in the orb writes a style on the HUD root, and no orb script runs its own frame loop', () => {
  for (const file of ['useOrbLight.js', 'OrbPhaseRing.jsx', 'useOrbPhase.js', 'KalmexOrb.jsx']) {
    const code = read('./' + file)
    assert.doesNotMatch(code, /root\.style\.|documentElement\.style\.|\.style\.setProperty\('--k-orb|\.style\.setProperty\('--k-glass-light/, file)
    for (const m of code.matchAll(/const (\w+) = [^\n]*=>[\s\S]*?\n {4}\}/g)) assert.doesNotMatch(m[0], new RegExp(`requestAnimationFrame\\(${m[1]}\\)`), `${file}: ${m[1]} schedules itself every frame`)
  }
})

test('the writing animation keeps its period and respects reduced motion', () => {
  const css = read(KIT + 'glass.css')
  const selector = '[data-k-light="writing"] .k-glass::after'
  assert.equal(rule(css, selector).animation, 'k-glass-voice 15.111s linear infinite')
  const reduced = css.slice(css.indexOf('@media (prefers-reduced-motion: reduce)'))
  assert.equal(rule(reduced, '[data-k-light] .k-glass::after').animation, 'none')
})
