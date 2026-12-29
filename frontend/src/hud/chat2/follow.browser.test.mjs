// The chat stays at its newest line until the person scrolls. The browser reports every scroll, also one the page made
// itself, a moment later: what arrived or changed size in between must not count as "the person scrolled up".
import test from 'node:test'
import assert from 'node:assert/strict'
import { browserSession } from './exchangeBrowser.mjs'
import { WIDE_CASES } from './exchangeCaseFakes.mjs'
import { settled } from './exchangeChecks.mjs'
import { limit } from '../../testLimit.mjs'

const below = el => el.evaluate(async log => {
  for (let i = 0; i < 6; i++) await new Promise(done => requestAnimationFrame(done))
  return Math.round(log.scrollHeight - log.scrollTop - log.clientHeight)
})
/** More text at the end of the chat, `before` and `after` the page's own scroll to its newest line, all in one turn. */
const grow = (el, before, after) => el.evaluate((log, sizes) => {
  const last = [...log.querySelectorAll('[data-testid="chat2-request"]')].at(-1)
  const add = height => last.append(Object.assign(document.createElement('div'), { style: `flex:none;height:${height}px` }))
  add(sizes.before)
  log.scrollTop = log.scrollHeight
  add(sizes.after)
}, { before, after })

test('the chat follows its newest line until the person scrolls, also when text arrives before a scroll is reported', { timeout: limit(120000) }, async ({ signal }) => {
  const problems = []
  for await (const { page, show } of browserSession({ width: 1366, height: 600 }, problems, { signal })) {
    for (const size of [{ width: 1366, height: 600, phone: false }, { width: 390, height: 700, phone: true }]) {
      await page.setViewportSize({ width: size.width, height: size.height })
      await show(WIDE_CASES.longQuestion, size)
      assert.equal(await page.evaluate(settled), true)
      const log = page.locator('[data-hud="transcript"]')
      await grow(log, 900, 300)
      assert.ok(await below(log) <= 4, `${size.width}: at the newest line after two pieces of text in one turn`)
      await grow(log, 100, 100)
      assert.ok(await below(log) <= 4, `${size.width}: still at the newest line`)
      // text that arrives does not switch the fade at the bottom on for a frame
      await log.evaluate(el => {
        window.__fades = 0
        const was = el.style.maskImage
        new MutationObserver(() => { if (el.style.maskImage !== was) window.__fades++ }).observe(el, { attributes: true, attributeFilter: ['style'] })
        el.querySelector('[data-testid="chat2-request"]').append(Object.assign(document.createElement('div'), { style: 'flex:none;height:120px' }))
      })
      assert.ok(await below(log) <= 4)
      assert.equal(await page.evaluate(() => window.__fades), 0, `${size.width}: no flash of the fade`)

      // a scroll of the person is kept, whatever arrives below it
      await log.evaluate(el => { el.dispatchEvent(new WheelEvent('wheel')); el.scrollTop -= 400 })
      const read = await below(log)
      assert.ok(read > 300, `${size.width}: the person reads above the newest line`)
      await log.evaluate(el => el.querySelector('[data-testid="chat2-column"]').append(
        Object.assign(document.createElement('div'), { style: 'flex:none;height:200px' })))
      assert.ok(await below(log) >= read + 190, `${size.width}: a message below does not move the place that is read`)
    }
  }
  assert.deepEqual(problems, [])
})

test('a press that is held on the chat keeps moving it for as long as it is held', { timeout: limit(60000) }, async ({ signal }) => {
  const problems = []
  for await (const { page, show } of browserSession({ width: 1366, height: 600 }, problems, { signal })) {
    await show(WIDE_CASES.longQuestion, { width: 1366, height: 600, phone: false })
    assert.equal(await page.evaluate(settled), true)
    const log = page.locator('[data-hud="transcript"]')
    await grow(log, 1500, 0)
    assert.ok(await below(log) <= 4)
    // the scrollbar held for longer than a second, then drawn up in two moves
    await log.evaluate(el => el.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, buttons: 1 })))
    await page.waitForTimeout(1200)
    await log.evaluate(el => { el.scrollTop -= 300 })
    assert.ok(Math.abs(await below(log) - 300) <= 2, 'the first move holds')
    await page.waitForTimeout(1200)
    await log.evaluate(el => { el.scrollTop -= 300 })
    assert.ok(Math.abs(await below(log) - 600) <= 2, 'the second move holds')
    // let go: from now on a scroll the browser makes is not the person's
    await page.evaluate(() => window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, buttons: 0 })))
    await page.waitForTimeout(1200)
    await log.evaluate(el => { el.scrollTop -= 200 })
    assert.ok(Math.abs(await below(log) - 600) <= 3, 'the place read is taken again')
  }
  assert.deepEqual(problems, [])
})
