// Only a saved document has its own frame inside an answer, proven on the drawn page in a real browser.
//
// Every case of exchangeCaseFakes.mjs (the cases carry every kind of answer part the data contract names; exchange.test.mjs
// fails on a kind with none) is drawn on the real chat screen (test-fixtures/chat-exchange.test.jsx: ChatScreen.jsx with
// its own runtime and stream reader, the kit, the HUD's styles) at 1366x768,
// and at 390x844 on the phone page. Then, by computed style, never by a
// class name or a source file:
// - inside an exchange window, an element (or its ::before or ::after) that draws a box fails: a ground of its own (a
//   background colour or image that differs from its parent's), a border on two sides or more (one side is a rule),
//   a box shadow, a backdrop filter or an outline; unless the kit itself declares the
//   element's role as an allowed inner block by `data-k-inner` (code, table, quote and image, whose insides are the
//   kit's; the face of a control (the control, or the kit's inner span of one) and a state mark of one line, the
//   element itself only; a list item, only the bullet the kit draws before it), on an element of that role's kind (the
//   composer sits under the windows, never in one, so it needs no role);
// - the answers to a question stand as one list with one thin border (owner, 27 Dec 2026: never a row of equal buttons): a group
//   with a name that holds controls and nothing else may have it, and no ground, shadow or outline;
// - the transcript around the windows (a late result's notice between them, a status line) is checked the same way;
// - a window inside a window fails;
// - nothing is drawn over the page (a portal: a popover, a dialog, a menu) before the person does anything;
// - every button a case draws is pressed, one at a time on a fresh screen, and whatever it opens over the page is
//   checked the same way (the overlay's own frame is what the kit marks `data-k-overlay`; anything else in it is
//   checked, and a portal the kit did not draw is checked whole).
// The box test opens both views in the same browser.
//
import { createServer } from 'vite'
import { chromium } from '@playwright/test'
import { existsSync, mkdirSync, realpathSync, rmSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { CASES, KEEP_CASE, WIDE_CASES } from './exchangeCaseFakes.mjs'
import { PHONE } from '../../shell/phone.js'
import { containersNow, recordSizes, settled, shapeMoves, shapeTake, sidesOf, sizeCheck, sizeRules, transcriptBounds } from './exchangeChecks.mjs'

const FRONTEND = fileURLToPath(new URL('../../../', import.meta.url))
// The app draws the HUD from 640px wide and the phone page below it (shell/App.jsx PHONE): 390 wide is always the phone
// page.
export const SIZES = [
  { name: '1366x768', width: 1366, height: 768 },
  { name: '390x844 phone', width: 390, height: 844, phone: true },
]
const SHOTS = process.env.KALMEX_EXCHANGE_SHOTS || ''      // a folder: a screenshot of every case at every size
const ONLY = process.env.KALMEX_EXCHANGE_ONLY ? process.env.KALMEX_EXCHANGE_ONLY.split(',') : null

// ------------------------------------------------------------------ in the page

/** Runs in the page: what draws a box in the windows, between them, and over the page. */
function pageCheck() {
  // the roles the kit may declare (`data-k-inner`), the kinds of element each may sit on, and whether the kit owns its
  // insides (whole) or only the element itself
  const ROLES = {
    code: { tags: ['PRE', 'CODE'], whole: true },
    table: { tags: ['TABLE', 'DIV'], whole: true },
    quote: { tags: ['BLOCKQUOTE'], whole: true },
    image: { tags: ['IMG', 'PICTURE', 'CANVAS', 'svg'], whole: true },
    // Check the document's frame as well as every element inside it. Its head is the control that opens it.
    document: { tags: ['SECTION'], whole: false, fits: el => el.hasAttribute('data-output-id')
      && el.querySelector(':scope > .k-doccard__open[role="button"][data-output-id] > h3') },
    // the face of a control: the control itself, or the kit's inner span of one (never a span standing alone)
    control: { tags: ['BUTTON', 'LABEL', 'INPUT', 'SELECT', 'TEXTAREA', 'A', 'SPAN', 'DIV'], whole: false,
      fits: (el) => el.tagName === 'DIV' ? el.getAttribute('role') === 'button' && el.tabIndex === 0 : el.tagName !== 'SPAN' || !!el.parentElement?.closest('button, a, label, [role="button"], [role="menuitem"], [role="option"], [role="tab"]') },
    // a state mark (a chip, a dot): one line at most, so a block of words never passes as a mark; the ring around Kalmex's orb has no words
    mark: { tags: ['SPAN', 'I'], whole: false, fits: (el) => el.getBoundingClientRect().height <= (el.textContent ? 40 : 46) },
    item: { tags: ['LI'], whole: false, pseudoOnly: true },
  }
  const alpha = (c) => {
    if (!c || c === 'transparent') return 0
    const m = c.match(/rgba?\(([^)]*)\)/)
    if (!m) return 1
    const p = m[1].split(/[\s,/]+/).filter(Boolean)
    return p.length > 3 ? parseFloat(p[3]) : 1
  }
  const ground = (cs) => [alpha(cs.backgroundColor) > 0 ? cs.backgroundColor : '', cs.backgroundImage && cs.backgroundImage !== 'none' ? cs.backgroundImage : '']
    .join(' ').trim()
  const name = (el) => {
    const id = el.getAttribute('data-testid') || el.getAttribute('data-hud') || el.getAttribute('data-k-part') || ''
    const cls = typeof el.className === 'string' ? el.className.trim().split(/\s+/).slice(0, 3).join('.') : ''
    return `${el.tagName.toLowerCase()}${cls ? '.' + cls : ''}${id ? `[${id}]` : ''}`
  }
  const why = (el, pseudo) => {
    const cs = getComputedStyle(el, pseudo)
    if (pseudo && (cs.content === 'none' || cs.content === 'normal')) return []
    if (cs.display === 'none' || cs.visibility === 'hidden') return []
    const out = []
    const own = ground(cs)
    const documentFrame = !pseudo && el.getAttribute('data-k-inner') === 'document'
    if (!documentFrame && own && own !== (pseudo ? '' : el.parentElement ? ground(getComputedStyle(el.parentElement)) : '')) out.push(`a ground (${own.slice(0, 60)})`)
    const sides = ['Top', 'Right', 'Bottom', 'Left'].filter(s => parseFloat(cs[`border${s}Width`]) > 0
      && !['none', 'hidden'].includes(cs[`border${s}Style`]) && alpha(cs[`border${s}Color`]) > 0)
    if (documentFrame) {
      if (sides.length !== 4) out.push('a document without its frame')
    } else if (sides.length >= 2) out.push(`a border (${sides.join(', ').toLowerCase()})`)
    if (cs.boxShadow && cs.boxShadow !== 'none') out.push('a shadow')
    const backdrop = cs.backdropFilter || cs.webkitBackdropFilter
    if (backdrop && backdrop !== 'none') out.push('a backdrop filter')
    if (cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) > 0 && alpha(cs.outlineColor) > 0) out.push('an outline')
    return out
  }
  /** The answers to a question: a named group of controls and nothing else, with a border as its only box. */
  const answers = (el) => el.matches('div[role="group"]:is([aria-label], [aria-labelledby])') && el.children.length > 0
    && [...el.children].every(one => one.getAttribute('data-k-inner') === 'control')
  /** Every box inside `container` (and the container itself when `self`), each "<where>: <element>: <why>". */
  const boxes = (container, where, { self = false, frame = () => false, windows = true } = {}) => {
    const found = []
    const visit = (el, top) => {
      if (!top && !windows && el.hasAttribute('data-k-exchange')) return      // a window: checked on its own
      const role = el.getAttribute('data-k-inner')
      const declared = role && ROLES[role] && ROLES[role].tags.includes(el.tagName) && (!ROLES[role].fits || ROLES[role].fits(el))
        ? ROLES[role] : null
      if (!top || self) {
        if (el.hasAttribute('data-k-exchange')) found.push(`${where}: ${name(el)}: a window inside a window`)
        if ((!declared || declared.pseudoOnly || role === 'document') && !frame(el)) {
          for (const pseudo of declared?.pseudoOnly ? [null] : [null, '::before', '::after']) {
            const w = why(el, pseudo).filter(one => pseudo || !one.startsWith('a border') || !answers(el))
            if (w.length) found.push(`${where}: ${name(el)}${pseudo || ''}: ${w.join(', ')}`)
          }
        }
        if (role && !declared) found.push(`${where}: ${name(el)}: data-k-inner="${role}" on an element that is not of that role`)
        if (declared && declared.whole) return
      }
      for (const child of el.children) visit(child, false)
    }
    visit(container, true)
    return found
  }
  const windows = [...document.querySelectorAll('[data-k-exchange]')].filter(w => !w.parentElement.closest('[data-k-exchange]'))
  const inWindows = windows.flatMap((w, i) => boxes(w, `window ${i + 1} (${w.getAttribute('data-request-id') || ''})`))
  // what the transcript draws between and around the windows (a late result's notice, a status line): no box either
  const between = [...document.querySelectorAll('[data-hud="transcript"]')].flatMap(n => boxes(n, 'the transcript, outside the windows', { windows: false }))
  // over the page: every element the screen put outside its own root (a portal)
  const root = document.getElementById('root')
  const overlays = [...document.body.children].filter(el => el !== root && el.tagName !== 'SCRIPT' && el.getClientRects().length)
  // the kit's notice layers (the toast, the captions) stand in the page before anyone acts; anything else over the page
  // was opened
  const opened = overlays.filter(el => el.getAttribute('data-k-overlay') !== 'notice')
  // the cards beside the chat are boxes by design; on a phone they stand in a sheet over the page
  const over = overlays.filter(o => !o.matches('.cb-shade')).flatMap((o, i) => {
    const kit = o.matches('[data-k-overlay]') || !!o.querySelector('[data-k-overlay]')
    // the steps of an answer are the kit's chart, whose steps are boxes by design
    return boxes(o, `over the page ${i + 1} (${name(o)})`, { self: !kit, frame: (el) => el.hasAttribute('data-k-overlay') || el.matches('.k-flow__node') })
  })
  const buttons = [...document.querySelectorAll('[data-k-exchange] button, [data-testid="chat2-late-notice"] button')]
    .filter(b => !b.closest('[data-k-exchange] [data-k-exchange]'))
  return { windows: windows.length, boxes: [...inWindows, ...between], overlays: opened.map(name), over, buttons: buttons.length }
}

// ------------------------------------------------------------------ the browser

const selectorOf = (mark) => (mark.testid ? `[data-testid="${mark.testid}"]` : `[data-hud="${mark.hud}"]`)
const BUTTONS = '[data-k-exchange] button, [data-testid="chat2-late-notice"] button'

/** Owns the browser and fixture server until the caller finishes or closes the iterator. */
export async function* browserSession(viewport, problems, {
  record = false, clock = record, signal, fixturePath = '/chat-exchange-test.html', capture = Boolean(SHOTS), launchArgs = [], ignoreDefaultArgs = [],
} = {}) {
  const cacheDir = resolve(FRONTEND, '.cache', `exchange-${process.pid}-${Date.now()}`)     // this run's own, removed after it
  const server = await createServer({ root: FRONTEND, cacheDir, envFile: false, logLevel: 'error',
    server: { host: '127.0.0.1', hmr: false, port: Number(process.env.KALMEX_EXCHANGE_PORT || 0), fs: { allow: [resolve(FRONTEND, '..'), realpathSync(join(FRONTEND, 'node_modules'))] } } })
  let browser
  const abort = () => { void browser?.close().catch(() => {}) }
  try {
    await server.listen()
    const base = `http://127.0.0.1:${server.httpServer.address().port}`
    const executablePath = [process.env.KALMEX_BROWSER, '/usr/bin/google-chrome', '/usr/bin/chromium',
      'C:/Program Files/Google/Chrome/Application/chrome.exe',
      'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].filter(Boolean).find(existsSync)
    browser = await chromium.launch({ headless: true, args: launchArgs, ignoreDefaultArgs, ...(executablePath ? { executablePath } : {}) })
    signal?.throwIfAborted()
    signal?.addEventListener('abort', abort, { once: true })
    const errors = []
    const open = async (size = viewport) => {
      const context = await browser.newContext({ reducedMotion: 'reduce', viewport: size })
      const page = await context.newPage()
      if (clock) await page.clock.install()
      if (record || clock) await page.addInitScript(recordSizes, { measure: record })
      // Each reader runs synchronously in the same page turn as the settled condition.
      await page.addInitScript(`
        window.__readExchangeStyles = async ({ kind, mark }) => {
          if (await (${settled})() !== true) throw new Error('style read before the chat settled')
          if (kind === 'transcript') return (${transcriptBounds})()
          if (kind === 'findings') return (${sizeCheck})()
          if (kind === 'boxes') return (${pageCheck})()
          if (kind === 'containers') return (${containersNow})()
          return {
            marked: !!document.querySelector(mark),
            boxes: (${pageCheck})(),
            findings: (${sizeCheck})(),
            asked: [...window.__kSizes.asked],
            readers: [...window.__kSizes.readers],
          }
        }
      `)
      const readStyles = (kind, mark) => page.evaluate(args => window.__readExchangeStyles(args), { kind, mark })
      page.setDefaultTimeout(20000)
      page.on('pageerror', e => errors.push(e.message))
      await page.route('**/*', route => (new URL(route.request().url()).hostname === '127.0.0.1' ? route.continue() : route.abort()))
      await page.route('**/chat-exchange-provider-test', route => route.fulfill({ body: 'Fixture sign-in destination' }))
      // the fixture page; again whenever a press left it (a sign-in that opens the provider's page), and afresh for a case
      // the person types into (a send that is never answered keeps the screen's own state in the page: the next one starts clean)
      const fixture = async (fresh = false) => {
        if (!fresh && await page.evaluate(() => typeof window.__show === 'function').catch(() => false)) return
        // the first load compiles the page's whole module graph in a cold vite (slow with other test files beside it):
        // it gets the fixture's own time, not the 20 s of an action
        await page.goto(`${base}${fixturePath}`, { waitUntil: 'domcontentloaded', timeout: 120000 })
        await page.waitForFunction(() => document.body.dataset.fixture === 'ready', null, { timeout: 120000 })
      }
      /** Draw a fresh case when the content or the app layout changes. */
      const show = async (c, size) => {
        if (!record) await fixture(!clock && !!c.act?.type)
        await page.evaluate((shown) => window.__show(shown), { frames: c.frames, setup: c.setup || {}, phone: !!size.phone })
        if (c.act?.type) {
          const box = page.locator('textarea').first()
          await box.fill(c.act.type)
          await box.press('Enter')
        }
        await page.waitForFunction(mark =>
          window.__exchangeStreamReady && document.querySelector('[data-k-exchange]') && document.querySelector(mark),
          selectorOf(c.mark))
        if (c.act) await page.getByTestId('chat-checking').waitFor({ state: 'attached' })
      }
      await fixture()
      const protocol = record && !capture ? await page.context().newCDPSession(page) : null
      const resize = async ({ width, height }) => {
        if (protocol) {
          await protocol.send('Emulation.setDeviceMetricsOverride', {
            width, height, screenWidth: width, screenHeight: height, deviceScaleFactor: 1, mobile: false,
            screenOrientation: { type: 'landscapePrimary', angle: 0 },
          })
        } else await page.setViewportSize({ width, height })
      }
      if (record) {
        await page.evaluate(() => {
          // Viewport media queries can flip before Chrome has laid out dynamic viewport units.
          const measure = document.createElement('div')
          measure.style.cssText = 'position:fixed;visibility:hidden;pointer-events:none;width:100dvw;height:100dvh'
          document.documentElement.append(measure)
          window.__waitForViewport = ({ width, height }) => {
            const matches = rect => rect.width === width && rect.height === height
            if (matches(measure.getBoundingClientRect())) return
            return new Promise(resolve => {
              const observer = new ResizeObserver(([change]) => {
                if (!matches(change.contentRect)) return
                observer.disconnect()
                resolve()
              })
              observer.observe(measure)
            })
          }
        })
      }
      return { page, show, resize, readStyles }
    }
    if (SHOTS) mkdirSync(SHOTS, { recursive: true })
    const { page, show, resize, readStyles } = await open()
    yield { page, show, resize, readStyles, open }
    for (const e of [...new Set(errors)]) problems.push(`page error: ${e}`)
  } finally {
    signal?.removeEventListener('abort', abort)
    await browser?.close()
    await server.close()
    rmSync(cacheDir, { recursive: true, force: true })
  }
}

async function inBrowser(viewport, work, options) {
  const problems = []
  for await (const { page, ...session } of browserSession(viewport, problems, options)) {
    await work(page, { ...session, problems })
  }
  return [...new Set(problems)]
}

/** Every case drawn at one size: the problems found ("<case> at <size>: <where>: <element>: <why>"). */
export async function boxesDrawn() {
  const inspect = async (size, { page, show, readStyles }, problems) => {
    for (const [name, c] of Object.entries(CASES).filter(([n]) => !ONLY || ONLY.includes(n))) {
      const at = `${name} at ${size.name}`
      let pressed = ''                                    // the button pressed last (said when a fresh screen fails)
      try {
        await show(c, size)
        const first = await readStyles('boxes')
        if (!first.windows) problems.push(`${at}: no exchange window drawn`)
        for (const b of first.boxes) problems.push(`${at}: ${b}`)
        for (const o of first.overlays) problems.push(`${at}: ${o} is open over the page before the person did anything`)
        if (SHOTS) await page.screenshot({ path: join(SHOTS, `${name}-${size.name.replace(/[^\w]+/g, '-')}.png`), animations: 'disabled' })
        // every button, pressed on a fresh screen: what it opens over the page is checked the same way
        for (let i = 0; i < first.buttons; i++) {
          if (i) {
            await show(c, size)
            await page.evaluate(settled, {})
          }
          pressed = ''
          const button = page.locator(BUTTONS).nth(i)
          if (!(await button.count()) || !(await button.isEnabled())) continue
          const label = (await button.getAttribute('data-testid')) || (await button.getAttribute('aria-label')) || `button ${i + 1}`
          pressed = `, on the fresh screen after pressing ${label}`
          // A sign-in leaves the fixture. Await its offline destination as part of the single press.
          if (label === 'chat2-reconnect') {
            await Promise.all([page.waitForURL('**/chat-exchange-provider-test'), button.dispatchEvent('click')])
            continue
          }
          await button.dispatchEvent('click')
          const after = await readStyles('boxes')
          for (const b of after.over) problems.push(`${at}, after ${label}: ${b}`)
          for (const b of after.boxes) problems.push(`${at}, after ${label}: ${b}`)
        }
      } catch (error) {
        problems.push(`${at}${pressed}: the case could not be drawn: ${String(error.message || error).split('\n')[0]}`)
      }
    }
  }
  const [first, ...rest] = SIZES
  return inBrowser({ width: first.width, height: first.height }, async (page, { show, readStyles, problems, open }) => {
    await Promise.all([
      inspect(first, { page, show, readStyles }, problems),
      ...rest.map(async size => {
        const fixture = await open({ width: size.width, height: size.height })
        await inspect(size, fixture, problems)
      }),
    ])
  }, { clock: true })
}

// ------------------------------------------------------------------ the size guard

// the sizes people use, beside the sizes found in the page: the phone (390), a tablet (768), a small laptop (1024) and
// the computer (1366), the owner's test widths; every width is drawn at a short height (a phone on its side) and a tall
// one (a phone or a tablet upright below 768px wide, the owner's 768 from it); and a short laptop screen
export const COMMON_WIDTHS = [390, 768, 1024, 1366]
export const SHORT = 390
export const tallOf = (width) => (width < 768 ? 844 : 768)
export const COMMON_SIZES = [{ width: 1366, height: 600 }, { width: 1024, height: 600 }]
// the sweep that finds the switches no stylesheet names: every SWEEP px over each axis's range, then to the pixel
const SWEEP = 32
const RANGE = { width: [320, 1920], height: [320, 1200] }
// S28 - CHAT-PANEL-NARROW fix 2: the sweep covers the plane, not four lines. Each layout (the HUD and the phone page) is
// swept across the whole width at each of these heights (a phone on its side, a short laptop, the owner's 768, a tall
// phone or tablet) and across the whole height at each common width; then, for every switch found on either axis, along
// the other axis at both of its sides, again until no new side appears (a switch that holds only where width and height
// meet, as a short laptop window, is crossed by the first lines and then found on both its edges).
const SWEEP_HEIGHTS = [SHORT, 600, 768, 844]
const SWEEP_WIDTHS = COMMON_WIDTHS
const MAX_LINES = 48                                     // a layout with more switch lines than this fails by name

const phoneAt = (page) => page.evaluate((query) => matchMedia(query).matches, PHONE)
const sizeOn = (axis, v, other) => (axis === 'width' ? { width: v, height: other } : { width: other, height: v })

/** The screen sizes a list of media or container conditions switches at: both sides of each, on its axis; a width at
 *  the short and the tall height, a height at every common width, a part naming both axes at each pair of its sides. */
export function sizesOfConditions(conditions) {
  const sizes = []
  const unknown = []
  for (const condition of conditions) {
    for (const part of sidesOf(condition)) {
      if (part.unknown.length) unknown.push(`${part.unknown.join(', ')} in "${condition}"`)
      if (part.width.length && part.height.length) {
        for (const width of part.width) for (const height of part.height) sizes.push({ width, height, why: condition })
      } else if (part.width.length) {
        for (const width of part.width) sizes.push({ width, height: SHORT, why: condition }, { width, height: tallOf(width), why: condition })
      } else {
        for (const height of part.height) for (const width of COMMON_WIDTHS) sizes.push({ width, height, why: condition })
      }
    }
  }
  return { sizes, unknown }
}

/** One case, drawn on its layout, swept along one axis: every screen size where its drawn elements switch (to the
 *  pixel, and seen to switch back), and where an element an @container rule queries crosses the rule's threshold. */
async function sweepCase({ page, show, resize, readStyles, take = args => page.evaluate(shapeTake, args) }, c, { phone, axis, other }, containerRules) {
  const base = sizeOn(axis, axis === 'width' ? (phone ? 390 : 1366) : (phone ? 844 : 768), other)
  await resize(base)
  await show(c, { ...base, phone })
  if (!containerRules.length) await page.evaluate(settled, {})
  const watch = containerRules.length ? await readStyles('containers') : []
  const paths = watch.map(w => w.path)
  const steps = []
  for (let v = RANGE[axis][0]; v <= RANGE[axis][1]; v += SWEEP) {
    await resize(sizeOn(axis, v, other))
    const now = await take({ phone: PHONE, keep: true, expect: phone, watch: paths })
    if (now.phone === phone) steps.push(v)            // else the other layout is drawn at this size
  }
  const { moves, containers } = await page.evaluate(shapeMoves, {})
  const found = []
  const bisect = async (a, b, same) => {
    while (b - a > 1) {
      const m = Math.floor((a + b) / 2)
      if (await same(m)) a = m
      else b = m
    }
    return (await same(a)) && !(await same(b)) && (await same(a)) ? b : null   // seen to switch, and to switch back
  }
  for (const { step, before } of moves) {
    const keys = Object.keys(before)
    const same = async (v) => {
      await resize(sizeOn(axis, v, other))
      const now = (await take({ keys })).shape
      return keys.every(k => (now[k] ?? null) === before[k])
    }
    const at = await bisect(steps[step - 1], steps[step], same)
    if (at !== null) found.push({ axis, at, other, what: `${keys[0]} ${before[keys[0]]}` })
  }
  // an @container rule: the screen sizes where an element it may query crosses its threshold
  for (const rule of containerRules) {
    for (const part of sidesOf(rule.query)) {
      for (const cax of ['width', 'height']) {
        for (let k = 0; k < part[cax].length; k += 2) {
          const n = part[cax][k]                       // the last px of the lower side
          for (const { path } of watch.filter(w => !rule.name || w.name.split(/\s+/).includes(rule.name))) {
            for (let i = 1; i < containers.length; i++) {
              const s0 = containers[i - 1][path]?.[cax]
              const s1 = containers[i][path]?.[cax]
              if (s0 == null || s1 == null || (s0 <= n) === (s1 <= n)) continue
              const below = s0 <= n
              const same = async (v) => {
                await resize(sizeOn(axis, v, other))
                const size = (await take({ keys: [], watch: [path] })).containers[path]?.[cax]
                return size != null && (size <= n) === below
              }
              const at = await bisect(steps[i - 1], steps[i], same)
              if (at !== null) found.push({ axis, at, other, what: `@container ${rule.name} ${rule.query} on ${path}` })
            }
          }
        }
      }
    }
  }
  return found
}

/** S28 - CHAT-PANEL-NARROW fix 2: one case, on its layout, swept over the plane: along the width at every height of
 *  SWEEP_HEIGHTS and along the height at every width of SWEEP_WIDTHS, then along the other axis at both sides of every
 *  switch found, until no new side appears. Returns the switches found and the corners where a width switch and a height
 *  switch found on a line through it meet (drawn on both sides of both edges), and `over` when the lines ran out. */
export async function sweepPlane(session, c, phone, containerRules) {
  const lines = new Map()
  const add = (axis, other) => {
    const across = axis === 'width' ? 'height' : 'width'
    if (other < RANGE[across][0] || other > RANGE[across][1]) return
    if (!lines.has(`${axis}@${other}`)) lines.set(`${axis}@${other}`, { axis, other, done: false })
  }
  SWEEP_HEIGHTS.forEach(h => add('width', h))
  SWEEP_WIDTHS.forEach(w => add('height', w))
  const found = []
  let over = false
  for (let line = [...lines.values()].find(l => !l.done); line; line = [...lines.values()].find(l => !l.done)) {
    if ([...lines.values()].filter(l => l.done).length >= MAX_LINES) { over = true; break }
    line.done = true
    for (const sw of await sweepCase(session, c, { phone, axis: line.axis, other: line.other }, containerRules)) {
      found.push(sw)
      const across = sw.axis === 'width' ? 'height' : 'width'
      add(across, sw.at - 1)
      add(across, sw.at)
    }
  }
  // the corners: a width switch at W and a height switch found on a line at W - 1 or W, each pair of their sides
  const corners = []
  for (const w of found.filter(f => f.axis === 'width')) {
    for (const h of found.filter(f => f.axis === 'height' && (f.other === w.at || f.other === w.at - 1))) {
      for (const width of [w.at - 1, w.at]) for (const height of [h.at - 1, h.at]) corners.push({ width, height })
    }
  }
  return { found, corners, over }
}

/** Discover viewport edges once and draw the same plan. CSS and matchMedia contribute their
 *  pixel pairs. The plane sweep contributes the pairs and corners found by observing JavaScript and containers.
 *  The standard viewport corners and the shortest HUD at each candidate width stay in the plan. */
const sizeCases = Object.entries({ ...CASES, ...WIDE_CASES })
export const SIZE_GROUPS = 4

export async function* sizeSweep({ group, only = ONLY, signal } = {}) {
  const groups = Array.from({ length: SIZE_GROUPS }, (_, index) =>
    sizeCases.slice(Math.floor(index * sizeCases.length / SIZE_GROUPS), Math.floor((index + 1) * sizeCases.length / SIZE_GROUPS))
      .filter(([name]) => !only || only.includes(name)))
  const selected = group === undefined ? groups : [groups[group]]
  const cases = selected.flat()
  const problems = []
  const report = () => [...new Set(problems.splice(0))]
  const drawn = []
  const conditions = new Set([PHONE])
  const leastHud = new Map()
  const done = new Map()
  const edges = new Map()
  const swept = new Set()
  const sweeps = []
  const key = ({ width, height }) => `${width}x${height}`

  for await (const { page, show, resize, readStyles, open } of browserSession({ width: 1366, height: 768 }, problems, { record: true, signal })) {
    const session = { page, show, resize, readStyles }
    let phoneSession
    const probe = await page.context().browser().newPage()
    const hud = async (width, height) => {
      await probe.setViewportSize({ width, height })
      return !await phoneAt(probe)
    }
    const rules = await page.evaluate(sizeRules)
    const containerRules = rules.container
    rules.media.forEach(query => conditions.add(query))
    for (const { query, name } of containerRules) {
      if (!sidesOf(query).length) problems.push(`a container rule (${name} ${query}) names no size the guard can draw`)
    }

    const plan = async () => {
      const { sizes, unknown } = sizesOfConditions(conditions)
      for (const query of unknown) problems.push(`a media condition names ${query}: the size guard cannot draw its sides`)
      const common = [...sizes, ...COMMON_SIZES,
        ...COMMON_WIDTHS.flatMap(width => [{ width, height: SHORT }, { width, height: tallOf(width) }])]
      for (const width of new Set(common.map(s => s.width))) {
        if (!leastHud.has(width)) {
          let [lo, hi] = RANGE.height
          if (await hud(width, lo) || !await hud(width, hi)) leastHud.set(width, 0)
          else {
            while (hi - lo > 1) {
              const mid = Math.floor((lo + hi) / 2)
              if (await hud(width, mid)) hi = mid
              else lo = mid
            }
            leastHud.set(width, hi)
          }
        }
        const height = leastHud.get(width)
        if (height) common.push({ width, height: height - 1 }, { width, height })
      }
      const bySize = new Map()
      const want = (size, names) => {
        if (size.width < RANGE.width[0] || size.height < RANGE.height[0]) return
        const id = key(size)
        const pending = names.filter(name => !done.get(id)?.has(name))
        if (!pending.length) return
        const entry = bySize.get(id) || { size, names: new Set() }
        pending.forEach(name => entry.names.add(name))
        bySize.set(id, entry)
      }
      const names = cases.map(([name]) => name)
      for (const size of common) want(size, names)
      for (const [name, sizes] of edges) for (const size of sizes) want(size, [name])
      return [...bySize.values()].sort((a, b) => a.size.width - b.size.width || a.size.height - b.size.height)
    }

    const draw = async ({ page, show, resize, readStyles }, name, c, size, first) => {
      const label = `${key(size)}${size.phone ? ' phone' : ''}`
      const at = `${name} at ${label}`
      await resize(size)
      try {
        await page.evaluate(({ width, height }) => window.__waitForViewport({ width, height }), size)
        if (first) await show(c, size)
        const inspect = () => readStyles('sizes', selectorOf(c.mark))
        let result = await inspect()
        if (!first && (!result.marked || !result.boxes.windows || result.boxes.boxes.length
          || result.boxes.overlays.length || result.findings.length)) {
          // Confirm on a fresh case at the same size, as the old shards did. Resizing a mounted
          // transcript can leave it at a different scroll position even with the same content.
          await show(c, size)
          result = await inspect()
        }
        const { marked, boxes, findings, asked, readers } = result
        if (!marked) problems.push(`${at}: the case's mark is missing`)
        if (!boxes.windows) problems.push(`${at}: no exchange window drawn`)
        for (const box of boxes.boxes) problems.push(`${at}: ${box}`)
        for (const overlay of boxes.overlays) problems.push(`${at}: ${overlay} is open over the page before the person did anything`)
        for (const finding of findings) problems.push(`${at}: ${finding}`)
        if (SHOTS) await page.screenshot({ path: join(SHOTS, `sizes-${name}-${label.replace(/[^\w]+/g, '-')}.png`), animations: 'disabled' })
        return { asked, readers }
      } catch (error) {
        problems.push(`${at}: the case could not be drawn: ${String(error.message || error).split('\n')[0]}`)
        return { asked: [], readers: [] }
      }
    }

    const layouts = new Map()
    let todo = await plan()
    for (let round = 0; todo.length && round < 6; round++, todo = await plan()) {
      for (const { size, names } of todo) {
        const id = key(size)
        if (!layouts.has(id)) layouts.set(id, !await hud(size.width, size.height))
        size.phone = layouts.get(id)
        const label = `${id}${size.phone ? ' phone' : ''}`
        drawn.push(names.size === cases.length ? label : `${label} (${[...names].join(', ')})`)
      }
      const pendingSweeps = new Map()
      for (const batch of round === 0 ? selected : [cases]) {
        for (const [name, c] of batch) {
          if (process.env.KALMEX_EXCHANGE_PROGRESS) console.log(`drawing ${name}`)
          for (const phone of [true, false]) {
            const layout = phone ? 'phone page' : 'HUD'
            const targets = todo.filter(({ size, names }) => size.phone === phone && names.has(name))
            for (const [index, { size }] of targets.entries()) {
              const { asked, readers } = await draw(session, name, c, size, index === 0)
              asked.forEach(query => conditions.add(query))
              const fresh = readers.filter(reader => !swept.has(`${layout} ${reader}`))
              const container = `${layout} @container ${name}`
              if (!fresh.length && (!containerRules.length || swept.has(container))) continue
              fresh.forEach(reader => swept.add(`${layout} ${reader}`))
              swept.add(container)
              const sweepId = `${layout} ${name}`
              const pending = pendingSweeps.get(sweepId) || { name, c, fresh: [], phone, layout }
              pending.fresh.push(...fresh)
              pendingSweeps.set(sweepId, pending)
            }
          }
        }
        if (round === 0) yield report()
      }
      for (const { size, names } of todo) {
        done.set(key(size), new Set([...(done.get(key(size)) || []), ...names]))
      }
      // Each plane owns its viewport and clock. Keep cases sequential on each
      // page, then merge both sets of edges in the original discovery order.
      const pending = [...pendingSweeps.values()]
      const scan = async (phone) => {
        const entries = pending.filter(entry => entry.phone === phone)
        if (!entries.length) return
        const view = phone ? (phoneSession ??= await open()) : session
        for (const entry of entries) {
          entry.plane = await sweepPlane(view, entry.c, phone, containerRules)
          const asked = await view.page.evaluate(() => [...window.__kSizes.asked])
          asked.forEach(query => conditions.add(query))
        }
      }
      await Promise.all([scan(true), scan(false)])
      for (const { name, fresh, layout, plane } of pending) {
        sweeps.push(`${name} on the ${layout}, for ${fresh.length ? fresh.join('; ') : 'its @container rules'}`)
        const sizes = edges.get(name) || []
        for (const { axis, at, other } of plane.found) sizes.push(sizeOn(axis, at - 1, other), sizeOn(axis, at, other))
        edges.set(name, [...sizes, ...plane.corners])
        if (plane.over) problems.push(`${name} on the ${layout}: the sweep found more than ${MAX_LINES} lines of switches`)
      }
      if (round === 0) yield report()
    }
    if (todo.length) problems.push(`the size guard still has ${todo.length} sizes to draw after six discovery rounds`)
  }
  console.log(`drawn: ${drawn.join(', ')}`)
  if (drawn.length < 2) problems.push(`the sizes found: ${drawn.join(', ')}`)
  if (sweeps.length) console.log(`swept: ${sweeps.join(' | ')}`)
  return report()
}

// ------------------------------------------------------------------ a layout switch keeps what the person is doing

/** S28 - CHAT-PANEL-NARROW fix 2 (check 2, M3): the fixture page drawn as the app draws its workspace (the phone page or
 *  the HUD by PHONE, asked live, each its own screen and runtime, under the chat's one store, chatKeep.js). The person
 *  reads above the newest line, types words without sending them, and opens the report; then, again with the model
 *  menu open instead of the report, the window crosses every edge of the phone switch on both axes, to the other side
 *  and back. After every crossing the other layout is drawn and the words, the open report or menu and the place read
 *  are all still there. Returns the problems found and the crossings made. */
export async function keptAcrossSwitches() {
  const WORDS = 'words I am still typing and have not sent'
  const crossings = []
  const result = await inBrowser({ width: 1366, height: 768 }, async (page, { problems }) => {
    const phoneOf = () => page.evaluate((q) => matchMedia(q).matches, PHONE)
    // the edges: every pair of sizes a pixel apart, on one axis, among the sides of each part of PHONE, where the app
    // draws the phone page on one side and the HUD on the other
    const pairs = []
    for (const part of sidesOf(PHONE)) {
      const ws = part.width.length ? part.width : [1366]
      const hs = part.height.length ? part.height : [768]
      for (const width of ws) for (const height of hs) {
        for (const [dw, dh] of [[1, 0], [0, 1]]) {
          const b = { width: width + dw, height: height + dh }
          if ((dw && !ws.includes(b.width)) || (dh && !hs.includes(b.height))) continue
          pairs.push([{ width, height }, b])
        }
      }
    }
    const edges = []
    for (const [a, b] of pairs) {
      await page.setViewportSize(a)
      const pa = await phoneOf()
      await page.setViewportSize(b)
      const pb = await phoneOf()
      if (pa !== pb && !edges.some(([x, y]) => key(x) === key(a) && key(y) === key(b))) edges.push(pa ? [b, a] : [a, b])   // [the HUD's side, the phone's]
    }
    const axes = new Set(edges.map(([a, b]) => (a.width !== b.width ? 'width' : 'height')))
    if (!axes.has('width') || !axes.has('height')) problems.push(`the phone switch was crossed on ${[...axes].join(' and ') || 'no axis'} only`)
    // what is kept, read from the drawn page
    const state = () => page.evaluate(() => {
      const panel = document.querySelector('[data-hud="chat-panel"]')
      const log = document.querySelector('[data-hud="transcript"]')
      const top = log ? log.getBoundingClientRect().top : 0
      const at = log ? [...log.querySelectorAll('[data-testid="chat2-request"][id^="chat2-request-"]')].find(n => n.getBoundingClientRect().bottom > top + 1) : null
      return { phone: panel?.getAttribute('data-phone') === 'true', words: document.querySelector('[data-testid="chat2-input"]')?.value ?? null,
        report: !!document.querySelector('[data-testid="history-open"]'), menu: !!document.querySelector('[data-testid="chat-model-popover"]'),
        place: at ? at.id : null, newest: log ? log.scrollHeight - log.scrollTop - log.clientHeight <= 60 : null }
    })
    const draw = async (size) => {
      await page.setViewportSize(size)
      await page.evaluate(settled, {})
      // the other layout's screen reads its chat again: wait until its rows are back
      await page.waitForFunction(() => document.querySelectorAll('[data-testid="chat2-request"][id^="chat2-request-"]').length >= 4, null, { timeout: 10000 }).catch(() => {})
      await page.evaluate(settled, {})
    }
    for (const open of ['report', 'menu']) {
      await page.setViewportSize({ width: 1366, height: 768 })
      await page.evaluate((shown) => window.__show(shown), { frames: KEEP_CASE.frames, setup: KEEP_CASE.setup, follow: true })
      await page.locator('[data-testid="chat2-document"]').first().waitFor({ state: 'attached' })
      await page.waitForFunction(() => document.querySelectorAll('[data-testid="chat2-request"][id^="chat2-request-"]').length >= 4)
      await page.evaluate(settled, {})
      // read above the newest line: the second answer at the top of the answer area
      await page.evaluate(() => {
        const log = document.querySelector('[data-hud="transcript"]')
        const row = document.getElementById('chat2-request-q3')
        // the person's wheel: only a scroll of theirs moves the place read (ChatScreen.jsx)
        const by = row.getBoundingClientRect().top - log.getBoundingClientRect().top + 8
        log.dispatchEvent(new WheelEvent('wheel', { deltaY: by, bubbles: true }))
        log.scrollTop += by
      })
      await page.evaluate(settled, {})
      await page.locator('[data-testid="chat2-input"]').fill(WORDS)
      if (open === 'report') await page.locator('[data-testid="chat2-open"]').first().click()
      else await page.locator('[data-testid="chat-model"]').click()
      await page.locator(`[data-testid="${open === 'report' ? 'history-open' : 'chat-model-popover'}"]`).waitFor({ state: 'visible' })
      await page.evaluate(settled, {})
      // read above the newest line (a press scrolls its button into view): the second answer at the top of the answer area
      await page.evaluate(() => {
        const log = document.querySelector('[data-hud="transcript"]')
        const row = document.getElementById('chat2-request-q3')
        // the person's wheel: only a scroll of theirs moves the place read (ChatScreen.jsx)
        const by = row.getBoundingClientRect().top - log.getBoundingClientRect().top + 8
        log.dispatchEvent(new WheelEvent('wheel', { deltaY: by, bubbles: true }))
        log.scrollTop += by
      })
      await page.evaluate(settled, {})
      const before = await state()
      if (before.newest !== false || !before.place) problems.push(`with the ${open} open: the answer area is not read above its newest line before the crossings`)
      for (const [hud, phone] of edges) {
        for (const [size, want] of [[hud, false], [phone, true], [hud, false]]) {
          await draw(size)
          const now = await state()
          const at = `with the ${open} open, at ${key(size)} (${want ? 'the phone page' : 'the HUD'})`
          crossings.push(at)
          if (now.phone !== want) problems.push(`${at}: the ${now.phone ? 'phone page' : 'HUD'} is drawn`)
          if (now.words !== WORDS) problems.push(`${at}: the words typed are lost (the box holds "${now.words}")`)
          if (open === 'report' && !now.report) problems.push(`${at}: the open report is closed`)
          if (open === 'menu' && !now.menu) problems.push(`${at}: the open model menu is closed`)
          // the request read stays at the top edge (where this layout cannot scroll that far, the transcript shows its end)
          if (now.place !== before.place) problems.push(`${at}: the place read is lost (${now.newest ? 'the newest line' : now.place} instead of ${before.place})`)
          if (SHOTS) await page.screenshot({ path: join(SHOTS, `kept-${open}-${key(size)}.png`), animations: 'disabled' })
        }
      }
    }
  })
  return { problems: result, crossings }
}
const key = (s) => `${s.width}x${s.height}`
