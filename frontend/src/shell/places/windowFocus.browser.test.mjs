// The windows over the phone's home hold the focus until they close: what the page draws under them later can not be reached, and a
// window that takes the place of another one takes its focus too.
import test from 'node:test'
import assert from 'node:assert/strict'
import { browserSession } from '../../hud/chat2/exchangeBrowser.mjs'
import { NOW, FULL, MAILS } from '../deck/deckCases.mjs'
import { limit } from '../../testLimit.mjs'

test('the focus stays in the windows of the phone, whatever comes under them or changes in them', { timeout: limit(120000) }, async () => {
  const problems = []
  for await (const { page } of browserSession({ width: 390, height: 844 }, problems, { fixturePath: '/deck-test.html' })) {
    await page.clock.setFixedTime(new Date(NOW))
    const id = name => page.getByTestId(name)
    const inWindow = name => page.waitForFunction(name => document.activeElement.closest(`[data-k-layer] .k-win[data-k-id="${name}"]`), name, { timeout: 3000 })
      .catch(async () => assert.fail(`${name}: the focus is on ${await page.evaluate(() => document.activeElement.outerHTML.slice(0, 80))}`))
    const behind = () => page.evaluate(() => [...document.querySelectorAll('button, a[href], input')]
      .filter(el => el.getClientRects().length && !el.closest('[inert], [data-k-layer]')).map(el => el.textContent.trim()))
    await page.evaluate(props => window.__show(props), { today: FULL, mails: MAILS, phone: true, landing: true, ai: 'late' })
    await id('saved-deck').waitFor()
    await id('deck-menu-btn').click()
    await id('business-switcher').last().click()
    await id('businesses-window').waitFor()
    await inWindow('businesses')
    // the state of the AI is known only now, and its line comes under the window
    await page.evaluate(() => window.tellAi({ state: 'no_key', can_add_key: true }))
    const line = page.getByRole('button', { name: 'Add AI key', includeHidden: true })
    await line.waitFor({ state: 'attached' })
    assert.deepEqual(await behind(), [], 'nothing under the window can be reached')
    for (const [row, name] of [['open-connections', 'connections'], ['open-models', 'ai-models'], ['open-business-profile', 'business-profile']]) {
      const closed = page.locator('[data-places][data-open="false"] > button')
      for (let left = await closed.count(); left; left--) await closed.first().click()
      await id(row).click()
      await inWindow(name)
      assert.deepEqual(await behind(), [], name)
      await page.locator('[data-k-back]').last().click()
      await id(row).waitFor()
      await page.waitForFunction(row => document.activeElement.dataset.testid === row, row)        // back on the row that opened it
    }
    await page.locator('[data-k-close]').last().click()
    await id('businesses-window').waitFor({ state: 'detached' })
    assert.ok((await behind()).includes('Add AI key'), 'and it is there again when the windows are closed')
  }
  assert.deepEqual(problems, [])
})
