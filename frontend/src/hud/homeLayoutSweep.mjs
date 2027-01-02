import assert from 'node:assert/strict'
import { after } from 'node:test'
import { basename } from 'node:path'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { browserSession, COMMON_SIZES, COMMON_WIDTHS, SHORT, sizesOfConditions, sweepPlane, tallOf } from './chat2/exchangeBrowser.mjs'
import { drawn as pageDrawn, settled, shapeTake, sizeCheck, sizeRules } from './chat2/exchangeChecks.mjs'
import { KEEP_CASE, WIDE_CASES } from './chat2/exchangeCaseFakes.mjs'
import { PHONE } from '../shell/phone.js'
import { homeLayoutChecks } from './homeLayoutChecks.mjs'

const shots = process.env.KALMEX_HOME_SHOTS
const fixedSizes = process.env.KALMEX_HOME_SIZES?.split(',').map(value => {
  const [width, height] = value.split('x').map(Number)
  return { width, height }
})
const start = { width: 1366, height: 768 }
const ticketSizes = [start, { width: 1920, height: 1080 }, { width: 640, height: 768 },
  { width: 768, height: 768 }, { width: 1024, height: 420 }, { width: 390, height: 844 },
  { width: 320, height: 320 }, { width: 320, height: 1200 },
  { width: 1920, height: 320 }, { width: 1920, height: 1200 }]
const id = (name) => `[data-testid="${name}"]`
const bySize = ({ width, height }) => `${width}x${height}`
const modes = ['main', 'chat', 'overview', 'businesses', 'work']
const chatRequired = ['chat2-input', 'chat2-send', 'chat-attach', 'chat-model'].map(id)
const cornerRequired = ['overview-lamp', 'language-btn', 'logout-btn', 'chat-menu-btn', 'work-launcher', 'orb-mode-toggle'].map(id)
const phoneRequired = ['business-switcher', 'phone-new-chat', 'phone-chats', 'work-launcher', 'chat-close'].map(id)
const panels = { businesses: id('businesses-window'), work: '[data-hud="work-window"]' }

async function* homeSessions(problems, signal) {
  const sessionOptions = { record: true, signal, fixturePath: '/home-layout-test.html', capture: Boolean(shots),
    launchArgs: ['--disable-webgl'] }
  for await (const { page, resize, readStyles } of browserSession(start, problems, sessionOptions)) {
    yield [{ page, resize, readStyles }]
  }
}

async function* inspectHome(sessions, problems, standaloneStage) {
  const conditions = new Set([PHONE])
  const edges = []
  const checked = new Map()
  const progress = (line) => { if (process.env.KALMEX_HOME_PROGRESS) console.log(`${Math.round(performance.now() / 1000)}s ${line}`) }
  const collect = ({ media, asked }) => [...media, ...asked].forEach(condition => conditions.add(condition))
  const layoutModes = { hud: modes, phone: ['chat', 'businesses', 'work'] }
  const bind = ({ page, resize, readStyles }) => {
    // Advance fixture frames without paying the browser's display refresh interval at each probe.
    const frames = async (fn, args) => {
      const measured = page.evaluate(fn, args)
      const [result] = await Promise.all([measured, page.clock.runFor(64)])
      return result
    }
    // The page has drawn its last change (the browser's own next frame, which the fixture clock does not run), then it is still.
    const settle = async () => {
      await page.waitForFunction(pageDrawn, null, { timeout: 20000 })
      await frames(settled, {})
    }
    const take = (args) => frames(shapeTake, args)
    const phoneAt = () => page.evaluate(query => matchMedia(query).matches, PHONE)
    const show = async (mode, phone, discovery = false) => {
      const chat = mode === 'chat' || mode === 'overview'
      const sample = discovery ? WIDE_CASES.longQuestion : KEEP_CASE
      await page.evaluate(args => window.__show(args), { phone, chat, frames: sample.frames, setup: sample.setup })
      const mark = phone || chat ? id(sample.mark.testid) : id('overview-lamp')
      await page.locator(mark).waitFor({ state: 'attached' })
      await settle()
    }
    const draw = async (mode, phone) => {
      if (mode === 'overview' && !phone) await page.locator(id('overview-lamp')).evaluate(el => el.click())
      const panel = panels[mode]
      if (panel) {
        await page.locator(id(mode === 'businesses' ? 'business-switcher' : 'work-launcher')).evaluate(el => el.click())
        await page.locator(panel).waitFor({ state: 'attached' })
      }
      await settle()
    }
    const switchSize = async (size) => {
      await resize(size)
      await page.evaluate(wanted => window.__waitForViewport(wanted), size)
    }

    return { page, readStyles, rawResize: resize, resize: switchSize, phoneAt, show, draw, settle, take, list: () => page.evaluate(sizeRules) }
  }
  const views = sessions.map(bind)

  for (const [index, [layout, states]] of Object.entries(layoutModes).entries()) {
    if (standaloneStage !== undefined && standaloneStage !== index) continue
    const discovered = new Set()
    if (!fixedSizes) await Promise.all(views.map(async session => {
      const { page, rawResize, resize, show, draw, list } = session
      const swept = new Set()
      const phone = layout === 'phone'
      const viewport = phone ? { width: 390, height: 844 } : start
      for (const mode of layout === 'hud' ? ['main', 'overview', 'chat', 'businesses', 'work'] : states) {
        await resize(viewport)
        await show(mode, phone, true)
        await draw(mode, phone)
        discovered.add(mode)
        const rules = await list()
        collect(rules)
        // The same reader runs in multiple states. A newly mounted reader or a container rule
        // needs its own plane, as in the exchange sweep.
        const fresh = rules.readers.filter(reader => !swept.has(reader))
        fresh.forEach(reader => swept.add(reader))
        if (!fresh.length && !rules.container.length) continue
        progress(`discovering ${layout} ${mode} (${fresh.length} readers)`)
        await page.evaluate(() => { window.__kSizes.recordReaders = false })
        const plane = await sweepPlane({ ...session, resize: rawResize, show: async () => {} }, null, phone, rules.container)
        await page.evaluate(() => { window.__kSizes.recordReaders = true })
        for (const { axis, at, other } of plane.found) {
          for (const side of [at - 1, at]) edges.push(axis === 'width' ? { width: side, height: other } : { width: other, height: side })
        }
        edges.push(...plane.corners)
        progress(`discovered ${layout} ${mode} (${plane.found.length} edges)`)
        if (plane.over) problems.push(`${mode}: home switch discovery exceeded its line budget`)
        collect(await list())
      }
    }))
    if (!fixedSizes) assert.equal(discovered.size, states.length, `missing ${layout} discovery states`)
    yield problems.splice(0)
  }
  if (standaloneStage === 0 || standaloneStage === 1) return
  if (standaloneStage === 2 && !fixedSizes) {
    for (const session of views) {
      await session.show('chat', false, true)
      collect(await session.list())
      await session.show('chat', true, true)
      collect(await session.list())
    }
  }

  for (let round = 0; round < 6; round++) {
    const { sizes, unknown } = sizesOfConditions(conditions)
    for (const condition of unknown) problems.push(`home sweep cannot draw the sides of ${condition}`)
    const candidates = fixedSizes || [...ticketSizes, ...COMMON_SIZES, ...sizes, ...edges,
      ...COMMON_WIDTHS.flatMap(width => [{ width, height: SHORT }, { width, height: tallOf(width) }])]
    const pending = new Map(candidates.map(size => [bySize(size), size]))
    for (const size of checked.values()) for (const label of size) pending.delete(label)
    if (!pending.size) break
    const inspected = new Set()
    let planned = 0
    await Promise.all(views.map(async ({ page, resize, phoneAt, show, draw, settle, list }) => {
      const targets = { hud: [], phone: [] }
      for (const [label, size] of pending) {
        await resize(size)
        const phone = await phoneAt()
        targets[phone ? 'phone' : 'hud'].push({ label, size, phone })
      }
      for (const [layout, states] of Object.entries(layoutModes)) {
        const drawn = targets[layout]
        planned += drawn.length * states.length
        if (!drawn.length) continue
        for (const mode of states) {
          progress(`drawing ${layout} ${mode} at ${drawn.length} sizes`)
          const first = drawn[0]
          await resize(first.size)
          await show(mode, first.phone)
          await draw(mode, first.phone)
          for (const { label, size, phone } of drawn) {
            await resize(size)
            await page.evaluate(() => {
              const transcript = document.querySelector('[data-hud="transcript"]')
              if (!transcript) return undefined
              transcript.dispatchEvent(new WheelEvent('wheel'))
              if (!transcript.scrollTop) return undefined
              // The browser delivers the scroll event on a real frame, which the fixture clock does not advance:
              // wait for it, so the page has drawn what a reader sees after this scroll before it is judged.
              return new Promise(resolve => {
                transcript.addEventListener('scroll', () => resolve(), { once: true })
                transcript.scrollTop = 0
              })
            })
            await settle()
            const panel = panels[mode]
            const chat = !panel && (phone || mode === 'chat' || mode === 'overview')
            const required = phone ? (panel ? [] : phoneRequired) : [...cornerRequired,
              ...((mode === 'main' || mode === 'overview') ? [id('business-switcher'), id('tile-deck'), id('tile-tasks')] : []),
              ...((mode === 'chat' || mode === 'overview') ? [id('chat-close')] : [])]
            if (panel) required.push(panel, `${panel} [data-k-close]`)
            if (chat) required.push(...chatRequired)
            const findings = await page.evaluate(homeLayoutChecks, { required, panel })
            inspected.add(`${mode} ${label}`)
            if (chat) findings.push(...await page.evaluate(sizeCheck))
            for (const finding of findings) problems.push(`${label} ${mode}: ${finding}`)
            if (shots && (mode === (phone ? 'chat' : 'overview') || ticketSizes.some(ticket => bySize(ticket) === label))) {
              await page.screenshot({ path: join(shots, `${label}-${mode}.png`), animations: 'disabled' })
            }
            collect(await list())
          }
        }
        const key = layout
        checked.set(key, [...(checked.get(key) || []), ...drawn.map(({ label }) => label)])
      }
    }))
    assert.equal(views.length, 1)
    assert.ok(planned >= pending.size * layoutModes.phone.length)
    assert.equal(inspected.size, planned, 'each planned size and mode must be checked')
    if (round === 5) problems.push('home sweep discovered more than six rounds of size queries')
  }
  assert.ok(checked.size > 0, 'no home sizes checked')
  for (const [view, sizes] of checked) console.log(`home sizes ${view}: ${sizes.join(', ')}`)
  if (problems.length) console.log([...new Set(problems)].slice(0, 80).join('\n'))
}

async function* homeSweep(signal, standaloneStage) {
  if (shots) mkdirSync(shots, { recursive: true })
  const problems = []
  for await (const sessions of homeSessions(problems, signal)) yield* inspectHome(sessions, problems, standaloneStage)
  return problems
}

// One process may be given all three files: then they share one sweep. Started one by one, each file finds the switches
// itself, or draws the CSS edges and the fixed cases.
const stageCount = 3
const files = new Set(process.argv.slice(1).map(file => basename(file)))
const shared = Array.from({ length: stageCount }, (_, i) => i).every(i => files.has(`homeLayout.browser.${i + 1}.test.mjs`))
const controller = new AbortController()
const sweep = shared ? homeSweep(controller.signal) : null
let next = 0

if (shared) after(() => sweep.return())

export async function checkHomeStage(index, signal) {
  if (!shared) {
    const standalone = homeSweep(signal, index)
    const problems = []
    let result
    do {
      result = await standalone.next()
      problems.push(...result.value)
    } while (!result.done)
    const findings = [...new Set(problems)]
    assert.equal(findings.length, 0, findings.slice(0, 80).join('\n'))
    return
  }
  assert.equal(index, next++, 'the home layout stages must run in file order')
  const abort = () => controller.abort(signal.reason)
  signal.addEventListener('abort', abort, { once: true })
  try {
    const { value, done } = await sweep.next()
    assert.equal(done, index === stageCount - 1, 'the home layout stages must run to the end')
    const findings = [...new Set(value)]
    assert.equal(findings.length, 0, findings.slice(0, 80).join('\n'))
  } finally {
    signal.removeEventListener('abort', abort)
  }
}
