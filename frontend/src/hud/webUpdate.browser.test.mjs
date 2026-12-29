import test from 'node:test'
import assert from 'node:assert/strict'
import { join } from 'node:path'
import { browserSession } from './chat2/exchangeBrowser.mjs'
import { limit } from '../testLimit.mjs'

const sizes = [{ width: 1440, height: 900 }, { width: 390, height: 844 }]
const shots = process.env.KALMEX_VERSION_SHOTS
const shot = async (page, label) => {
  await page.evaluate(() => document.fonts.ready)
  if (shots) await page.screenshot({ path: join(shots, label + '-' + page.viewportSize().width + '.png') })
}
const back = page => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))

test('web updates, an entrance press, a single status line and selected History tabs', { timeout: limit(180000) }, async () => {
  const errors = []
  for await (const { page } of browserSession(sizes[0], errors, { fixturePath: '/home-layout-test.html' })) {
    const base = new URL(page.url()).origin
    page.setDefaultTimeout(30000)
    let id = 'b'
    await page.route('**/version.json', route => {
      if (id === 'missing') return route.fulfill({ status: 404 })
      if (id === 'html') return route.fulfill({ contentType: 'text/html', body: '<html></html>' })
      return route.fulfill({ json: { id, news: ['Ask for a picture and it is made in the chat', 'One more'] } })
    })
    const mount = async build => {
      await page.waitForFunction(() => !!window.__show)
      await page.evaluate(build => window.__show({ frames: [], chat: true, setup: { build } }), build)
      await page.getByTestId('chat2-input').waitFor()
    }
    const line = page.getByTestId('web-update')
    const input = page.getByTestId('chat2-input')
    // Advance only the ten-minute build poll, not the HUD's render loop.
    await page.evaluate(() => {
      const schedule = window.setInterval
      window.setInterval = (fn, ms, ...args) => {
        if (ms === 600000) window.pollBuild = fn
        return schedule(fn, ms, ...args)
      }
    })
    await mount('a')
    await page.waitForFunction(() => !!window.pollBuild)
    await page.evaluate(() => window.pollBuild())
    await line.waitFor()
    await input.fill('A half written message')
    await Promise.all([page.waitForResponse('**/version.json'), back(page)])
    await line.waitFor()
    assert.match(await line.innerText(), /A new version of Kalmex is ready/)
    await line.getByRole('button', { name: "What's new" }).click()
    assert.match(await page.getByTestId('web-news').innerText(), /Ask for a picture/)
    await shot(page, 'update')
    await Promise.all([page.waitForEvent('domcontentloaded'), line.getByRole('button', { name: 'Reload' }).click()])
    await mount('b')
    assert.equal(await input.inputValue(), 'A half written message')
    await input.fill('')
    for (id of ['missing', 'html', 'b']) {
      await Promise.all([page.waitForResponse('**/version.json'), back(page)])
      assert.equal(await line.count(), 0)
    }
    id = 'answer'
    await page.evaluate(async () => (await import('/src/hud/activity.js')).setActivity({ state: 'thinking' }))
    await back(page)
    await line.waitFor()
    await page.evaluate(async () => (await import('/src/hud/activity.js')).resetActivity())
    id = 'upload'
    await page.locator('input[type=file]').first().setInputFiles({ name: 'note.txt', mimeType: 'text/plain', buffer: Buffer.from('draft') })
    await page.getByText('note.txt', { exact: true }).waitFor()
    await Promise.all([page.waitForResponse('**/version.json'), back(page)])
    await line.waitFor()
    assert.ok(await line.getByRole('button', { name: 'Reload' }).isDisabled())
    await page.getByRole('button', { name: /note.txt/ }).click()
    id = 'c'
    await Promise.all([page.waitForEvent('domcontentloaded'), back(page)])
    await mount('b')
    await Promise.all([page.waitForResponse('**/version.json'), back(page)])
    await page.waitForTimeout(250)
    assert.equal(await line.count(), 0)
    assert.equal(await input.count(), 1)
    id = 'window'
    await page.getByTestId('overview-lamp').click()
    await page.getByTestId('business-switcher').click()
    await page.getByTestId('businesses-window').waitFor()
    await back(page)
    await line.waitFor()
    assert.ok(await page.getByTestId('businesses-window').isVisible())
    await page.route('**/history/threads**', route => route.fulfill({ json: { threads: [], next_offset: null } }))
    const result = { id: '12345678-1234-4000-8000-123456789abc', mine: true, report_title: 'Bakery opening hours',
      completed_at: '2026-12-15T09:00:00Z', conversation_title: 'Winter schedule', preview: 'Open at eight on Saturday.' }
    const work = '12345678-1234-4000-8000-123456789def'
    let visits = 0
    await page.route('**/history/results**', route => route.fulfill({ json: route.request().url().endsWith(result.id)
      ? { ...result, work_id: work, answer: result.preview } : { results: [result], next_offset: null } }))
    await page.route('**/background/actions/result-visit**', route => {
      if (route.request().method() === 'POST' && new URL(route.request().url()).searchParams.get('work') === work) visits++
      return route.fulfill({ json: {} })
    })
    for (const size of sizes) {
      await page.setViewportSize(size)
      await page.evaluate(phone => {
        history.replaceState(null, '', '/history')
        window.__show({ frames: [], phone, setup: { history: true } })
      }, size.width < 600)
      for (const [i, name] of ['My chats', 'Shared with me', 'Results'].entries()) {
        const tab = page.getByRole('tab', { name, exact: true })
        await tab.click()
        await page.getByRole('tab', { name, selected: true }).waitFor()
        assert.equal(await page.getByRole('tab', { selected: true }).count(), 1)
        assert.match(await tab.evaluate(el => getComputedStyle(el).boxShadow), /inset/)          // the golden line under the chosen one
        assert.equal(new Set(await page.getByRole('tab').evaluateAll(tabs => tabs.map(tab => tab.offsetTop))).size, 1)
        await page.waitForTimeout(400)
        await shot(page, 'history-' + i)
      }
      assert.equal(visits, sizes.indexOf(size), 'a list preview is not a visit')
      await page.locator('[data-result]').first().click()
      await page.locator('[data-report-body]').waitFor()
      await page.waitForTimeout(900)
      assert.equal(visits, sizes.indexOf(size) + 1)
    }
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    for (const size of sizes) {
      await page.setViewportSize(size)
      await page.goto(base + '/entrance-test.html?view=main&pending=1', { waitUntil: 'commit' })     // the entrance is over in 4 s, the whole page may load longer
      const button = page.getByTestId('business-switcher')
      await page.locator('[data-entrance="run"]').first().waitFor({ state: 'attached' })
      await page.waitForTimeout(1650)
      const box = await button.boundingBox()
      assert.ok(box && await page.locator('[data-entrance="run"]').count())
      await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2)
      await page.getByTestId('businesses-window').waitFor()
      assert.equal(await page.getByTestId('businesses-window').count(), 1)
      assert.equal(await page.locator('[data-entrance="run"]').count(), 0)
      assert.ok((await page.getByTestId('businesses-window').boundingBox()).width >= 320)
      await shot(page, 'business')
      await page.getByTestId('businesses-window').locator('[data-k-close]').first().click()
      const status = page.locator('[data-hud="orb-mode"]')
      await status.getByText(/System check finished/).waitFor()
      assert.equal(await status.count(), 1)
      assert.equal(await page.locator('.k-toast.is-on').count(), 0)
      await shot(page, 'status')
    }
  }
  assert.deepEqual(errors, [])
})
