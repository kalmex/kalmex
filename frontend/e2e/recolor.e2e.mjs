// The kit's settings recolor the whole app. Every screen is drawn twice: with the shipped settings, and with
// the settings of the cyan light changed (then those of the gold light). Every painted color of the cyan light
// (text, edges, glows, gradients, SVG strokes, the frames the kit draws) must change, and so must the
// canvases (the waves, the orb's particles): measured element by element and pixel by pixel, with
// side-by-side screenshots. (The 0 hard-coded colors lint is src/hud/tokens.test.mjs.)
import { test, expect } from '@playwright/test'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { newPerson, SHOTS } from './helpers.mjs'

// each light and its shades (packages/kalmex-ui/src/tokens.css): the light as numbers for a glow, the working orb's ring
const CHANGE = {
  cyan: { '--k-cyan': '#ff3df0', '--k-light-cyan': '255,61,240' },
  gold: { '--k-gold': '#7dff3d', '--k-light-gold': '125,255,61', '--k-orb-ring-a': '#7dff3d', '--k-orb-ring-c': '#7dff3d', '--k-orb-halo': '#7dff3d' },
}
// what counts as "the cyan light" and "the gold light" when it is painted (hue in degrees)
const FAMILY = { cyan: [178, 202], gold: [28, 50] }

/** Every color painted by every element (and its ::before / ::after), as [path, property, r, g, b, a]. */
function paints() {
  const PROPS = ['color', 'background-color', 'background-image', 'border-top-color', 'border-right-color', 'border-bottom-color',
    'border-left-color', 'outline-color', 'box-shadow', 'text-shadow', 'fill', 'stroke', 'stop-color', 'filter', 'caret-color']
  const out = []
  const parse = (v) => {
    const found = []
    for (const m of String(v).matchAll(/rgba?\(([^)]+)\)|color\(srgb ([^)]+)\)/g)) {
      if (m[1]) { const p = m[1].split(/[\s,/]+/).filter(Boolean).map(Number); found.push([p[0], p[1], p[2], p[3] ?? 1]) }
      else { const p = m[2].split(/[\s/]+/).filter(Boolean).map(Number); found.push([p[0] * 255, p[1] * 255, p[2] * 255, p[3] ?? 1]) }
    }
    return found
  }
  // "not connected" is said in amber: a signal, not the brand's gold
  const probe = document.body.appendChild(document.createElement('i'))
  probe.style.color = 'var(--k-hud-amber)'
  const [signal] = parse(getComputedStyle(probe).color)
  probe.remove()
  const isSignal = (r, g, b) => r === signal[0] && g === signal[1] && b === signal[2]
  const all = [...document.querySelectorAll('body *')]
  all.forEach((el, i) => {
    // status lights (connected green, not-connected amber, session red) are signals, not the brand's lights
    if (el.closest('[data-k-signal]')) return
    for (const pseudo of ['', '::before', '::after']) {
      const cs = getComputedStyle(el, pseudo || null)
      if (cs.display === 'none' || cs.visibility === 'hidden' || (pseudo && cs.content === 'none')) continue
      for (const prop of PROPS) {
        // a border or outline color counts only when there is a border or outline to see
        if (prop.startsWith('border-') && parseFloat(cs[prop.replace('-color', '-width').replace(/-([a-z])/g, (_, c) => c.toUpperCase())]) === 0) continue
        if (prop === 'outline-color' && cs.outlineStyle === 'none') continue
        if (prop === 'color' && !el.textContent.trim() && !el.closest('svg')) continue
        if (prop === 'caret-color' && !['INPUT', 'TEXTAREA'].includes(el.tagName)) continue
        for (const [r, g, b, a] of parse(cs.getPropertyValue(prop))) if (a > 0.04 && !isSignal(r, g, b)) out.push([`${i}${pseudo}`, prop, r, g, b, a])
      }
    }
  })
  return out
}

function hue([r, g, b]) {
  const R = r / 255, G = g / 255, B = b / 255, max = Math.max(R, G, B), min = Math.min(R, G, B), d = max - min
  if (d === 0) return { h: 0, s: 0, v: max }
  let h = max === R ? ((G - B) / d) % 6 : max === G ? (B - R) / d + 2 : (R - G) / d + 4
  h = (h * 60 + 360) % 360
  return { h, s: d / max, v: max }
}
const inFamily = (rgb, fam) => { const { h, s, v } = hue(rgb); return h >= FAMILY[fam][0] && h <= FAMILY[fam][1] && s > 0.35 && v > 0.3 }

/** Share of the screen's lit pixels in each family, measured on the screenshot. */
async function pixelShare(page, png) {
  return page.evaluate(async ({ src, FAMILY }) => {
    const img = new Image(); img.src = src; await img.decode()
    const c = document.createElement('canvas'); c.width = img.width; c.height = img.height
    const x = c.getContext('2d'); x.drawImage(img, 0, 0)
    const d = x.getImageData(0, 0, c.width, c.height).data
    const count = { cyan: 0, gold: 0, lit: 0 }
    for (let i = 0; i < d.length; i += 16) {          // every 4th pixel
      const R = d[i] / 255, G = d[i + 1] / 255, B = d[i + 2] / 255
      const max = Math.max(R, G, B), min = Math.min(R, G, B), dd = max - min
      if (max < 0.3 || dd / max < 0.35) continue
      count.lit++
      let h = max === R ? ((G - B) / dd) % 6 : max === G ? (B - R) / dd + 2 : (R - G) / dd + 4
      h = (h * 60 + 360) % 360
      for (const f of ['cyan', 'gold']) if (h >= FAMILY[f][0] && h <= FAMILY[f][1]) count[f]++
    }
    return count
  }, { src: `data:image/png;base64,${png.toString('base64')}`, FAMILY })
}

/** Draw a screen with the shipped settings and with one light changed; compare. */
async function compare(browser, storage, path, fam, setup, name) {
  const run = async (override) => {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, storageState: storage, reducedMotion: 'reduce' })
    // a signal's amber is not the gold light: it is drawn grey both times, so that it is not counted
    await ctx.addInitScript((settings) => {
      const put = () => { const s = document.createElement('style'); s.textContent = `:root:root { ${Object.entries(settings).map((x) => x.join(': ')).join('; ')} }`; document.head.appendChild(s) }
      if (document.head) put(); else document.addEventListener('DOMContentLoaded', put)
    }, { '--k-hud-amber': '#888888', ...(override ? CHANGE[fam] : {}) })
    const page = await ctx.newPage()
    await page.goto(path)
    if (setup) await setup(page)
    await page.waitForTimeout(2500)
    const list = await page.evaluate(paints)
    const png = await page.screenshot()
    const share = await pixelShare(page, png)
    await ctx.close()
    return { list, png, share }
  }
  const before = await run(false)
  const after = await run(true)
  writeFileSync(join(SHOTS, `2-recolor-${name}-${fam}-before.png`), before.png)
  writeFileSync(join(SHOTS, `2-recolor-${name}-${fam}-after.png`), after.png)
  const key = (p) => `${p[0]}|${p[1]}`
  const afterBy = new Map()
  for (const p of after.list) { const k = key(p); if (!afterBy.has(k)) afterBy.set(k, []); afterBy.get(k).push(p) }
  const main = before.list.filter((p) => inFamily(p.slice(2, 5), fam))
  const unchanged = main.filter((p) => (afterBy.get(key(p)) || []).some((q) => Math.abs(q[2] - p[2]) + Math.abs(q[3] - p[3]) + Math.abs(q[4] - p[4]) < 3))
  return { main: main.length, unchanged: unchanged.map((p) => `${p[0]} ${p[1]} rgb(${p.slice(2, 5).map(Math.round)})`), pixels: { before: before.share, after: after.share } }
}

test('the kit\'s settings recolor the app: every painted cyan and gold changes, on every screen and canvas', async ({ page, browser }, info) => {
  test.skip(info.project.name !== 'chrome', 'measured in Chrome')
  test.setTimeout(240_000)
  await newPerson(page)
  const storage = await page.context().storageState()
  const screens = [
    ['login', '/login', null],
    ['signup', '/signup', null],
    ['main', '/', async (p) => { await p.waitForFunction(() => window.__kalmexHud) }],
    ['main-thinking', '/', async (p) => { await p.waitForFunction(() => window.__kalmexHud); await p.evaluate(() => window.__kalmexHud.setActivity({ state: 'thinking' })) }],
    ['chat', '/chat', async (p) => { await p.getByTestId('chat2-input').fill('hi'); await p.getByTestId('chat2-send').click(); await p.getByTestId('chat2-failed').first().waitFor(); await p.getByTestId('chat-menu-btn').click() }],
    ['work', '/', async (p) => { await p.getByTestId('work-launcher').click(); await p.getByTestId('orb-mode-toggle').click() }],
    ['models', '/', async (p) => { await p.getByTestId('orb-mode-toggle').click(); await p.getByTestId('mode-brain').click(); await p.getByTestId('models-window').waitFor() }],
  ]
  const report = {}
  for (const [name, path, setup] of screens) {
    // the sign-in screens are for logged-out people: open them without the session
    const store = name === 'login' || name === 'signup' ? { cookies: [], origins: [] } : storage
    for (const fam of ['cyan', 'gold']) {
      const r = await compare(browser, store, path, fam, setup, name)
      report[`${name}/${fam}`] = r
      expect.soft(r.unchanged, `${name}: ${fam} paints that did not change`).toEqual([])
      // the screenshot: the family's lit pixels almost all gone after the change
      if (r.pixels.before[fam] > 200) expect.soft(r.pixels.after[fam] / r.pixels.before[fam], `${name}: ${fam} pixels left`).toBeLessThan(0.05)
    }
  }
  writeFileSync(join(SHOTS, '2-recolor-report.json'), JSON.stringify(report, null, 1))
  const totals = Object.values(report).reduce((t, r) => ({ main: t.main + r.main, unchanged: t.unchanged + r.unchanged.length }), { main: 0, unchanged: 0 })
  console.log(`recolor: ${totals.main} main-color paints measured, ${totals.unchanged} unchanged`)
  expect(totals.main).toBeGreaterThan(100)
})
