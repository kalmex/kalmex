// Back in the real screens: the menu as it was left (its open fold, the scroll, the row that was pressed), by the arrow
// and by the browser's Back button, and X down to the chat. A window has the arrow only where it leads elsewhere than X.
import test from 'node:test'
import assert from 'node:assert/strict'
import { browserSession } from '../../hud/chat2/exchangeBrowser.mjs'

const cid = '12345678-1234-4000-8000-123456789abc'

for (const [name, size] of [['computer', { width: 1280, height: 560 }], ['phone', { width: 390, height: 700 }]]) {
  test(`Back returns to the menu as it was left, on the ${name}`, async () => {
    const problems = []
    for await (const { page } of browserSession(size, problems, { fixturePath: '/home-layout-test.html' })) {
      await page.evaluate(({ cid, phone }) => {
        window.history.replaceState(null, '', '/chat')
        window.__show({ frames: [], phone, theme: 'dark', setup: { history: cid } })
      }, { cid, phone: name === 'phone' })
      const id = x => page.getByTestId(x)
      if (name === 'computer') await id('overview-lamp').click()
      await id('business-switcher').click()
      await page.locator('[data-places="activity"] > button').click()
      const left = () => page.evaluate(() => ({ open: [...document.querySelectorAll('[data-places] > [aria-expanded="true"]')].length,
        scroll: Math.round(document.querySelector('.k-win__body')?.scrollTop ?? -1), focus: document.activeElement.dataset.testid }))
      for (const way of ['arrow', 'browser']) {
        await id('open-usage').scrollIntoViewIfNeeded()
        const { scroll } = await left()
        await id('open-usage').click()
        await id('usage-window').waitFor()
        if (way === 'arrow') await page.locator('[data-k-back]').click()
        else await page.goBack()
        await id('open-usage').waitFor()
        await page.waitForFunction(() => document.activeElement.dataset.testid === 'open-usage')
        assert.deepEqual(await left(), { open: 1, scroll, focus: 'open-usage' }, way)
      }
      await id('open-usage').click()
      await page.locator('[data-k-close]').last().click()
      await id('usage-window').waitFor({ state: 'detached' })
      assert.equal(await id('businesses-window').count(), 0, 'X closes the whole way')
      assert.equal(new URL(page.url()).pathname, '/chat')
      await page.waitForFunction(() => document.activeElement.dataset.testid === 'business-switcher')
    }
    assert.deepEqual(problems, [])
  })
}

for (const [name, size] of [['computer', { width: 1280, height: 800 }], ['phone', { width: 390, height: 844 }]]) {
  test(`the arrow stands only where it leads elsewhere than X, on the ${name}`, async () => {
    const problems = []
    for await (const { page } of browserSession(size, problems, { fixturePath: '/home-layout-test.html' })) {
      await page.evaluate(({ cid, phone }) => {
        window.history.replaceState(null, '', '/chat')
        window.__show({ frames: [], phone, theme: 'dark', setup: { history: cid,
          tasks: [{ id: 't1', title: 'Call the supplier', status: 'approved', due_date: null, due_time: null }] } })
      }, { cid, phone: name === 'phone' })
      const id = x => page.getByTestId(x)
      const bars = async () => ({ back: await page.locator('[data-k-back]').count(), close: await page.locator('[data-k-close]').count() })
      const shot = async (what) => process.env.KALMEX_SHOTS && page.screenshot({ path: `${process.env.KALMEX_SHOTS}/places-${name}-${what}.png` })
      const home = async () => {
        if (name === 'computer') {
          await id('overview-lamp').waitFor()
          if (!await id('business-switcher').isVisible()) await id('overview-lamp').click()
        }
        await id('business-switcher').waitFor()
      }
      await home()
      // straight from the home: both would lead home, so there is only X
      for (const address of ['/tasks', '/history']) {
        await page.evaluate((at) => window.__open(at), address)
        await page.locator('[data-k-close]').waitFor()
        assert.deepEqual(await bars(), { back: 0, close: 1 }, address)
        await shot(address.slice(1))
        await page.locator('[data-k-close]').click()
        await home()
        assert.equal(new URL(page.url()).pathname, '/chat')
      }
      // from the menu: the arrow leads to the menu, X home
      await id('business-switcher').click()
      const row = id('open-tasks')
      const folds = await page.locator('[data-places]').evaluateAll(list => list.map(el => el.dataset.places))
      for (const fold of folds) if (!await row.isVisible()) await page.locator(`[data-places="${fold}"] > button`).click()
      await row.click()
      await id('tasks-screen').waitFor()
      assert.deepEqual(await bars(), { back: 1, close: 1 }, 'from the menu')
      // a task over the week: only X, also while its name is being changed: nothing opens inside its window
      await page.locator('[data-task-id="t1"]').click()
      const dialog = page.locator('[data-k-dialog="task-detail"]')
      await dialog.waitFor()
      assert.equal(await dialog.locator('[data-k-back]').count(), 0)
      await shot('task')
      await dialog.getByRole('button', { name: 'Call the supplier', exact: true }).click()
      await dialog.locator('input[aria-label="Task name"]').waitFor()
      assert.equal(await dialog.locator('[data-k-back]').count(), 0)
      await page.keyboard.press('Escape')
      await dialog.getByRole('button', { name: 'Call the supplier', exact: true }).waitFor()
      await dialog.locator('[data-k-close]').click()
      await page.locator('[data-k-back]').click()
      await id('businesses-window').waitFor()
    }
    assert.deepEqual(problems, [])
  })
}
