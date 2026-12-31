// The orb shows the chat state (Chrome and WebKit, Safari's engine).
// The HUD activity is driven the way the chat drives it; each state must
// show on the ring, the particle cloud, the status bar and the state pill, the cloud must grow when
// Kalmex wakes and settle when it rests, it must dock with the ring in chat mode, and the frame rate
// must stay steady in every state.
import { test, expect } from '@playwright/test'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { newPerson, watchConsole, SHOTS } from './helpers.mjs'

const LABEL = { idle: 'STANDBY', thinking: 'READING' }
const PILL = { idle: null, thinking: 'THINKING' }

/** Bright cyan particle pixels around a point, and the radius holding 90% of them (from a screenshot). `upper`: only the
 *  half above the point is looked at (in the chat the orb's word stands under the ring, in the same cyan). */
async function cloud(page, png, cx, cy, upper = false) {
  return page.evaluate(async ({ src, cx, cy, upper }) => {
    const img = new Image(); img.src = src; await img.decode()
    const c = document.createElement('canvas'); c.width = img.width; c.height = img.height
    const x = c.getContext('2d'); x.drawImage(img, 0, 0)
    const d = x.getImageData(0, 0, c.width, c.height).data
    const sx = img.width / innerWidth
    const bins = new Array(24).fill(0)
    for (let y = Math.round((cy - 240) * sx); y < (cy + 240) * sx; y++) for (let xx = Math.round((cx - 240) * sx); xx < (cx + 240) * sx; xx++) {
      const r = Math.hypot(xx / sx - cx, y / sx - cy); if (r >= 240 || (upper && y / sx > cy)) continue
      const i = (y * c.width + xx) * 4
      if (d[i + 2] > 150 && d[i + 1] > 120 && d[i] < 140) bins[Math.floor(r / 10)]++
    }
    const total = bins.reduce((s, v) => s + v, 0)
    let acc = 0, r90 = 240
    for (let i = 0; i < bins.length; i++) { acc += bins[i]; if (acc >= 0.9 * total) { r90 = (i + 1) * 10; break } }
    return { pixels: total, r90 }
  }, { src: `data:image/png;base64,${png.toString('base64')}`, cx, cy, upper })
}

const fps = (page, ms = 2500) => page.evaluate((ms) => new Promise((done) => {
  let n = 0; const t0 = performance.now()
  const tick = () => { n++; if (performance.now() - t0 < ms) requestAnimationFrame(tick); else done(Math.round((n / (performance.now() - t0)) * 1000)) }
  requestAnimationFrame(tick)
}), ms)

test('the orb shows standby and reading, docks in chat, and keeps a steady frame rate', async ({ page, isMobile }, info) => {
  test.skip(isMobile || info.project.name === 'firefox', 'Chrome and WebKit (Safari) are the orb\'s browsers')
  test.setTimeout(150_000)
  const errors = watchConsole(page)
  await newPerson(page)
  await page.waitForFunction(() => window.__kalmexHud)
  const ring = await page.locator('[data-orb-ring]').boundingBox()
  const cx = ring.x + ring.width / 2, cy = ring.y + ring.height / 2
  const results = {}
  for (const state of ['idle', 'thinking', 'idle']) {
    await page.evaluate((state) => window.__kalmexHud.setActivity({ state }), state)
    await expect(page.locator('.kalmex-orb-wrap')).toHaveAttribute('data-state', state === 'thinking' ? 'reading' : state)
    await expect(page.locator('[data-hud="state-label"]')).toHaveText(LABEL[state])
    await expect(page.locator('[data-hud="root"]')).toHaveAttribute('data-orb-state', state)
    if (PILL[state]) await expect(page.locator('[data-hud="state-pill"]')).toHaveText(PILL[state])
    else await expect(page.locator('[data-hud="state-pill"]')).toHaveCount(0)
    await expect(page.locator('.kalmex-orb-wrap [data-phase="reading"]')).toHaveCount(state === 'thinking' ? 1 : 0)
    // the cloud eases to the state: wait until it holds still (slower graphics take longer to get there)
    let png, shape, last = -1
    for (let i = 0; i < 12; i++) {
      await page.waitForTimeout(i ? 1000 : 2500)
      png = await page.screenshot()
      shape = await cloud(page, png, cx, cy)
      if (Math.abs(shape.r90 - last) <= 10) break
      last = shape.r90
    }
    writeFileSync(join(SHOTS, `orb-${info.project.name}-${state}.png`), png)
    // the cloud keeps breathing in a state: the median of a few samples is its size
    const samples = [shape]
    for (let i = 0; i < 6; i++) { await page.waitForTimeout(300); samples.push(await cloud(page, await page.screenshot(), cx, cy)) }
    const mid = (k) => samples.map((x) => x[k]).sort((p, q) => p - q)[Math.floor(samples.length / 2)]
    shape = { pixels: mid('pixels'), r90: mid('r90') }
    const rate = await fps(page)
    results[results[state] ? `${state}-again` : state] = { ...shape, fps: rate }
  }
  console.log(info.project.name, 'states', JSON.stringify(results))
  for (const v of Object.values(results)) expect(v.pixels, 'the particle core is drawn').toBeGreaterThan(300)
  // Playwright's WebKit on Windows draws WebGL in software (a few frames a second at this size), so the
  // cloud's easing and the frame rate can only be judged where the graphics are real.
  const realGraphics = results.idle.fps >= 20
  if (!realGraphics) {
    info.annotations.push({ type: 'limit', description: `software WebGL at ${results.idle.fps} fps: cloud size and frame rate judged in Chrome; real Safari needs a Mac or an iPhone` })
  } else {
    // the cloud: small and dense at rest, wide awake (the original's 0.58 -> 1.5 ball radius)
    expect(results.thinking.r90).toBeGreaterThan(results.idle.r90 * 1.5)
    expect(results['idle-again'].r90).toBeLessThan(results.thinking.r90 * 0.7)
    // steady: no state drops below 40 frames a second on this computer
    for (const [k, v] of Object.entries(results)) expect(v.fps, `${k} frame rate`).toBeGreaterThan(40)
  }

  // chat mode: the ring docks to the upper right and the particles go with it
  await page.goto('/chat')
  await page.waitForTimeout(2500)
  const docked = await page.locator('[data-orb-ring]').boundingBox()
  const dx = docked.x + docked.width / 2, dy = docked.y + docked.height / 2
  expect(dx).toBeGreaterThan(1000)
  expect(dy).toBeLessThan(300)
  const chatPng = await page.screenshot()
  writeFileSync(join(SHOTS, `orb-${info.project.name}-chat.png`), chatPng)
  const inChat = await cloud(page, chatPng, dx, dy, true)
  expect(inChat.pixels, 'the particle cloud sits inside the docked ring').toBeGreaterThan(150)
  expect(inChat.r90).toBeLessThan(docked.width / 2)
  results.chat = inChat
  writeFileSync(join(SHOTS, `orb-${info.project.name}.json`), JSON.stringify(results, null, 1))
  console.log(info.project.name, JSON.stringify(results))
  expect(errors).toEqual([])
})

test('the screen stays when the file of the particles does not come, and they appear once it does', async ({ page }) => {
  test.setTimeout(120_000)
  await newPerson(page)
  let refused = 0
  await page.route('**/*KalmexCore3D*', (route) => { refused += 1; return route.abort() })
  await page.goto('/')
  await expect.poll(() => refused, { timeout: 30_000 }).toBeGreaterThan(0)
  await expect(page.locator('[data-orb-ring]')).toBeVisible()
  await expect(page.getByText('Something went wrong on this screen')).toHaveCount(0)
  await page.unroute('**/*KalmexCore3D*')
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  await expect(page.locator('[data-kalmex-core]')).toBeAttached({ timeout: 30_000 })
})
