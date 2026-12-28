// Side-by-side proof that the HUD and the orb match the current product.
//
// "Before" is the current product's code: the frontend as it was imported into this repository (the
// renamed copy of the live product, see docs/evidence/s03/HUD-PARITY.md), served by its own dev server
// with a small harness page that composes its orb layers exactly as its Chat page does. "After" is
// this app (dev server + local sign-in stand-in). Both run in the same Chrome, at 1440 x 900, with CSS
// animations paused at the same moment and the same seeded random numbers.
//
//   node scripts/hud-parity.mjs --before http://localhost:5299 --after http://localhost:5179 --auth http://127.0.0.1:54321 --out <folder>
//
// Writes before | after side-by-side images (webp) and report.json: DOM geometry of the ring, status
// bar, lamp and corner controls; the share of pixels that differ in the ring band and the status bar;
// and the particle cloud's radial profile in each state.
import { chromium } from '@playwright/test'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const arg = (name, fallback) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : fallback }
const BEFORE = arg('before', 'http://localhost:5299')
const AFTER = arg('after', 'http://localhost:5179')
const AUTH = arg('auth', 'http://127.0.0.1:54321')
const OUT = arg('out', join(process.cwd(), 'test-results', 'hud-parity'))
mkdirSync(OUT, { recursive: true })
const STATES = ['idle', 'thinking']
const VIEW = { width: 1440, height: 900 }

// the same random numbers and the same paused animation frame on both sides
const STEADY = () => {
  let s = 0x2f6b1a3d
  Math.random = () => { s |= 0; s = (s + 0x6d2b79f5) | 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296 }
  const css = document.createElement('style')
  css.textContent = '*, *::before, *::after { animation-play-state: paused !important; animation-delay: -0.8s !important; transition: none !important; caret-color: transparent !important; }'
  const put = () => document.head && document.head.appendChild(css)
  if (document.head) put(); else document.addEventListener('DOMContentLoaded', put)
}

async function signedInState(browser) {
  const email = `parity.${Date.now()}@example.com`
  const ctx = await browser.newContext({ viewport: VIEW })
  const page = await ctx.newPage()
  await page.goto(`${AFTER}/signup`)
  await page.getByLabel('Your name').fill('Dana Test')
  await page.getByLabel('Business name').fill('Test Studio')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password', { exact: true }).fill('correct horse 1')
  await page.getByRole('button', { name: 'Create workspace' }).click()
  await page.waitForURL(/check-email/)
  const mails = await (await fetch(`${AUTH}/__dev/outbox?email=${encodeURIComponent(email)}`)).json()
  await page.goto(mails.at(-1).link)
  await page.getByTestId('empty-workspace').waitFor()
  const state = await ctx.storageState()
  await ctx.close()
  return state
}

async function open(browser, side, url, storageState, after) {
  const ctx = await browser.newContext({ viewport: VIEW, storageState, deviceScaleFactor: 1 })
  // only this computer and the font service the current product loads its fonts from
  await ctx.route('**/*', (r) => {
    const h = new URL(r.request().url()).hostname
    return ['localhost', '127.0.0.1', 'fonts.googleapis.com', 'fonts.gstatic.com'].includes(h) ? r.continue() : r.abort()
  })
  if (side === 'before') {
    const now = Math.floor(Date.now() / 1000)
    await ctx.addInitScript((s) => { try { localStorage.setItem('sb-your-project-ref-auth-token', JSON.stringify(s)) } catch {} },
      { access_token: 'x.e30.x', refresh_token: 'r', token_type: 'bearer', expires_in: 3600, expires_at: now + 3600,
        user: { id: '00000000-0000-4000-8000-000000000001', aud: 'authenticated', role: 'authenticated', email: 'new@example.com', user_metadata: {}, app_metadata: {} } })
  }
  await ctx.addInitScript(STEADY)
  const page = await ctx.newPage()
  await page.goto(url)
  if (after) await after(page)
  await page.waitForTimeout(4500)
  return { ctx, page }
}

/** Geometry of the HUD parts both sides have. */
const geometry = (page) => page.evaluate(() => {
  const box = (sel) => { const el = document.querySelector(sel); if (!el) return null; const r = el.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map((v) => Math.round(v * 10) / 10) }
  return {
    ring: box('[data-orb-ring]'),
    lampFilament: box('[data-testid="overview-lamp"]'),
    chatMenu: box('[data-testid="chat-menu-btn"]'),
    modes: box('[data-testid="orb-mode-toggle"]'),
    logout: box('[data-testid="logout-btn"]'),
    chatInput: box('[data-testid="chat-input"]'),
    // the lamp's words, measured on the text itself: where the clock, date, greeting and status lights sit
    // (the words differ, a name or a date form, so x, y and the line height are what must match)
    lampText: (() => {
      const want = { clock: /^\d{1,2}:\d{2}( ?[AP]M)?$/i, date: /^[A-Za-z]{3},? /, greeting: /^good /i, kalmexLight: /^kalmex$/i }
      const out = {}
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
      for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        const s = n.nodeValue.trim()
        if (!s) continue
        const range = document.createRange()
        range.selectNodeContents(n)
        const r = range.getBoundingClientRect()
        if (r.width < 1 || r.x > 400 || r.y > 250) continue
        for (const [k, re] of Object.entries(want)) if (!out[k] && re.test(s)) out[k] = [r.x, r.y, r.width, r.height].map((v) => Math.round(v * 10) / 10)
      }
      return out
    })(),
    waves: !!document.querySelector('canvas'),
    orbState: document.querySelector('.kalmex-orb-wrap')?.getAttribute('data-state') || null
  }
})

/** Compare two screenshots inside the browser: pixel differences per region, the particle profile, a side-by-side picture. */
async function compare(page, a, b, regions, center, name) {
  return page.evaluate(async ({ a, b, regions, center, name }) => {
    const load = async (src) => { const i = new Image(); i.src = src; await i.decode(); return i }
    const [A, B] = await Promise.all([load(a), load(b)])
    const W = A.width, H = A.height
    const ctx = (img) => { const c = document.createElement('canvas'); c.width = W; c.height = H; const x = c.getContext('2d'); x.drawImage(img, 0, 0); return x.getImageData(0, 0, W, H).data }
    const da = ctx(A), db = ctx(B)
    const out = { regions: {}, profile: null }
    for (const [key, [x0, y0, x1, y1, mask]] of Object.entries(regions)) {
      let n = 0, diff = 0, sum = 0
      for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) {
        if (mask && Math.hypot(x - mask[0], y - mask[1]) < mask[2]) continue
        const i = (y * W + x) * 4
        const d = Math.max(Math.abs(da[i] - db[i]), Math.abs(da[i + 1] - db[i + 1]), Math.abs(da[i + 2] - db[i + 2]))
        n++; sum += d; if (d > 24) diff++
      }
      out.regions[key] = { pixels: n, differing: Math.round((diff / n) * 10000) / 100, meanDelta: Math.round((sum / n) * 100) / 100 }
    }
    // the particle cloud: bright cyan pixels by distance from the ring centre (10 px rings out to 200 px)
    const prof = (d) => {
      const bins = new Array(20).fill(0)
      for (let y = center[1] - 200; y < center[1] + 200; y++) for (let x = center[0] - 200; x < center[0] + 200; x++) {
        const r = Math.hypot(x - center[0], y - center[1]); if (r >= 200) continue
        const i = (y * W + x) * 4
        if (d[i + 2] > 150 && d[i + 1] > 120 && d[i] < 140) bins[Math.floor(r / 10)]++
      }
      return bins
    }
    const pa = prof(da), pb = prof(db)
    const total = (p) => p.reduce((s, v) => s + v, 0)
    const radius = (p) => { const t = total(p); let acc = 0; for (let i = 0; i < p.length; i++) { acc += p[i]; if (acc >= 0.9 * t) return (i + 1) * 10 } return 200 }
    out.profile = { before: { pixels: total(pa), radius90: radius(pa) }, after: { pixels: total(pb), radius90: radius(pb) } }
    // the side-by-side picture: before | after, half size
    const c = document.createElement('canvas'); c.width = W; c.height = Math.round(H / 2)
    const x = c.getContext('2d')
    x.drawImage(A, 0, 0, W / 2, H / 2); x.drawImage(B, W / 2, 0, W / 2, H / 2)
    x.fillStyle = 'rgba(0,0,0,.6)'; x.fillRect(0, 0, 150, 28); x.fillRect(W / 2, 0, 150, 28)  // color-lint: allow (evidence picture labels)
    x.fillStyle = '#fff'; x.font = '16px sans-serif'; x.fillText('BEFORE (current)', 8, 19); x.fillText('AFTER (Kalmex)', W / 2 + 8, 19)  // color-lint: allow (evidence picture labels)
    out.image = c.toDataURL('image/webp', 0.86)
    out.name = name
    return out
  }, { a: `data:image/png;base64,${a.toString('base64')}`, b: `data:image/png;base64,${b.toString('base64')}`, regions, center, name })
}

const browser = await chromium.launch({ channel: 'chrome' })
const storage = await signedInState(browser)
const report = { viewport: VIEW, states: {}, modes: {} }
const tool = await (await browser.newContext()).newPage()

for (const state of STATES) {
  const before = await open(browser, 'before', `${BEFORE}/orb-harness.html?state=${state}`)
  const after = await open(browser, 'after', `${AFTER}/`, storage, async (p) => {
    await p.waitForFunction(() => window.__kalmexHud)
    await p.evaluate((s) => window.__kalmexHud.setActivity({ state: s }), state)
  })
  const gb = await geometry(before.page), ga = await geometry(after.page)
  const [sa, sb] = [await before.page.screenshot(), await after.page.screenshot()]
  const ring = ga.ring
  const cx = Math.round(ring[0] + ring[2] / 2), cy = Math.round(ring[1] + ring[3] / 2)
  const r = await compare(tool, sa, sb, {
    // the gold ring band (outside the particle core), the status bar without its hint line, the waves at the right, below the workspace panel
    ringBand: [cx - 260, cy - 260, cx + 260, cy + 260, [cx, cy, 130]],
    statusBar: [510, 744, 930, 862],
    wavesRight: [1000, 450, 1440, 800]
  }, [cx, cy], `orb-${state}`)
  writeFileSync(join(OUT, `orb-${state}.webp`), Buffer.from(r.image.split(',')[1], 'base64'))
  report.states[state] = { before: gb, after: ga, regions: r.regions, particles: r.profile }
  await before.ctx.close(); await after.ctx.close()
  console.log(state, JSON.stringify(r.regions), JSON.stringify(r.profile))
}

for (const mode of ['main', 'chat']) {
  const before = await open(browser, 'before', `${BEFORE}/chat`, undefined, mode === 'chat' ? async (p) => { await p.waitForTimeout(2500); await p.mouse.click(5, 450); await p.keyboard.press('Tab') } : null)
  const after = await open(browser, 'after', `${AFTER}/${mode === 'chat' ? 'chat' : ''}`, storage)
  const gb = await geometry(before.page), ga = await geometry(after.page)
  const [sa, sb] = [await before.page.screenshot(), await after.page.screenshot()]
  const ring = ga.ring
  const cx = Math.round(ring[0] + ring[2] / 2), cy = Math.round(ring[1] + ring[3] / 2)
  const r = await compare(tool, sa, sb, {
    ringBand: [Math.max(0, cx - 260), Math.max(0, cy - 260), Math.min(1440, cx + 260), Math.min(900, cy + 260), [cx, cy, mode === 'chat' ? 102 : 130]],
    lamp: [0, 0, 400, 50],
    cornerControls: [1240, 820, 1440, 890]
  }, [cx, cy], `hud-${mode}`)
  writeFileSync(join(OUT, `hud-${mode}.webp`), Buffer.from(r.image.split(',')[1], 'base64'))
  // how far each lamp word moved (x, y, line height); 0 means it sits exactly where it does today
  const lampMoved = Object.fromEntries(Object.keys(gb.lampText || {}).filter((k) => ga.lampText && ga.lampText[k])
    .map((k) => [k, { dx: Math.round((ga.lampText[k][0] - gb.lampText[k][0]) * 10) / 10, dy: Math.round((ga.lampText[k][1] - gb.lampText[k][1]) * 10) / 10,
      dHeight: Math.round((ga.lampText[k][3] - gb.lampText[k][3]) * 10) / 10 }]))
  report.modes[mode] = { before: gb, after: ga, regions: r.regions, particles: r.profile, lampMoved }
  console.log(mode, 'lamp words moved', JSON.stringify(lampMoved))
  await before.ctx.close(); await after.ctx.close()
  console.log(mode, JSON.stringify(r.regions), JSON.stringify(r.profile))
}

writeFileSync(join(OUT, 'report.json'), JSON.stringify(report, null, 1))
await browser.close()
console.log(`written to ${OUT}`)
