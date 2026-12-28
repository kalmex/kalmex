// Test 5: first load speed. The sign-in page on a simulated mobile 4G connection (Lighthouse's mobile
// preset applied in the browser: 562.5 ms per request, 1.47 Mbit/s down, 675 kbit/s up, processor
// slowed 4x) on a phone-sized screen, served compressed like the real host, nothing cached. "Usable" is
// the moment the email field is on screen and accepts typing. Median of 3 loads must be under 2.5 s.
import { test, expect, devices } from '@playwright/test'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { serveDist } from '../scripts/serve-dist.mjs'
import { SHOTS } from './helpers.mjs'

const MOBILE_4G = { offline: false, latency: 562.5, downloadThroughput: (1474.56 * 1024) / 8, uploadThroughput: (675 * 1024) / 8 }

test('sign-in and sign-up pages on simulated mobile 4G are usable in under 2.5 s (median of 3 each, no cache)', async ({ browser }, info) => {
  test.skip(info.project.name !== 'chrome', 'network and processor throttling are Chrome features')
  test.setTimeout(300_000)
  const host = await serveDist()
  const pages = { login: [], signup: [] }
  try {
    for (const [path, runs] of Object.entries(pages)) for (let i = 0; i < 3; i++) {
      const { defaultBrowserType, ...phone } = devices['Pixel 7'] // eslint-disable-line no-unused-vars
      const ctx = await browser.newContext({ ...phone })
      const page = await ctx.newPage()
      const cdp = await ctx.newCDPSession(page)
      await cdp.send('Network.enable')
      await cdp.send('Network.setCacheDisabled', { cacheDisabled: true })
      await cdp.send('Network.emulateNetworkConditions', MOBILE_4G)
      await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })
      await page.addInitScript(() => {
        // the first frame where the email field is laid out, visible and enabled
        const check = () => {
          const el = document.querySelector('input[name="email"]')
          if (el && !el.disabled && el.getBoundingClientRect().height > 0 && getComputedStyle(el).visibility !== 'hidden') {
            window.__usableAt = performance.now()
            return
          }
          requestAnimationFrame(check)
        }
        requestAnimationFrame(check)
        new PerformanceObserver((l) => { for (const e of l.getEntries()) if (e.name === 'first-contentful-paint') window.__fcp = e.startTime }).observe({ type: 'paint', buffered: true })
      })
      let bytes = 0, requests = 0
      cdp.on('Network.loadingFinished', (e) => { bytes += e.encodedDataLength; requests++ })
      await page.goto(`http://127.0.0.1:${host.port}/${path}`, { waitUntil: 'commit' })
      await page.waitForFunction(() => window.__usableAt, null, { timeout: 30_000, polling: 50 })
      const usable = await page.evaluate(() => window.__usableAt)
      // and it really takes typing
      await page.locator('input[name="email"]').fill('someone@example.com')
      await expect(page.locator('input[name="email"]')).toHaveValue('someone@example.com')
      const fcp = await page.evaluate(() => window.__fcp || null)
      if (i === 0) await page.screenshot({ path: join(SHOTS, `5-speed-${path}-phone.png`) })
      runs.push({ usable: Math.round(usable), fcp: fcp && Math.round(fcp), requests, kB: Math.round(bytes / 1024) })
      await ctx.close()
    }
  } finally {
    await host.close()
  }
  const report = { preset: MOBILE_4G, cpuSlowdown: 4 }
  for (const [path, runs] of Object.entries(pages)) {
    const median = runs.map((r) => r.usable).sort((a, b) => a - b)[1]
    report[path] = { runs, median }
    console.log(`first load of /${path} (mobile 4G, 4x slower processor): usable at ${runs.map((r) => r.usable).join(', ')} ms, median ${median} ms; ` +
      `first paint ${runs.map((r) => r.fcp).join(', ')} ms; ${runs[0].requests} requests, ${runs[0].kB} kB`)
  }
  writeFileSync(join(SHOTS, '5-speed.json'), JSON.stringify(report, null, 1))
  for (const path of Object.keys(pages)) expect(report[path].median, `/${path} median`).toBeLessThan(2500)
})
