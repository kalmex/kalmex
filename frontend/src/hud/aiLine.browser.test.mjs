// What is wrong with the AI stands beside an open window, never on it, however many words it takes.
import test from 'node:test'
import assert from 'node:assert/strict'
import { browserSession } from './chat2/exchangeBrowser.mjs'
import { limit } from '../testLimit.mjs'

test('the line about the AI ends before an open window, at 1280 and 1366', { timeout: limit(90000) }, async () => {
  const problems = []
  for await (const { page } of browserSession({ width: 1280, height: 860 }, problems, { fixturePath: '/home-layout-test.html' })) {
    for (const width of [1280, 1366]) for (const state of ['no_key', 'key_rejected', 'no_credit']) {
      await page.setViewportSize({ width, height: 860 })
      await page.evaluate(state => window.__show({ frames: [], theme: 'dark', setup: { ai: { state, can_add_key: true } } }), state)
      if (!await page.getByTestId('business-switcher').isVisible()) await page.getByTestId('overview-lamp').click()
      await page.locator(`[data-ai-state="${state}"]`).waitFor()
      await page.getByTestId('business-switcher').click()
      await page.getByTestId('businesses-window').waitFor()
      const { line, window: begins } = await page.evaluate(() => ({
        line: Math.max(...[...document.querySelectorAll('[data-testid="ai-line"], [data-testid="ai-line"] *')].map(el => el.getBoundingClientRect().right)),
        window: document.querySelector('[data-k-id="businesses"]').getBoundingClientRect().left }))
      if (line > begins) problems.push(`${width} ${state}: the line ends at ${Math.round(line)}, the window begins at ${Math.round(begins)}`)
      await page.keyboard.press('Escape')
      await page.getByTestId('businesses-window').waitFor({ state: 'detached' })
    }
  }
  assert.deepEqual(problems, [])
})
