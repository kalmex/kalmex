import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { browserSession, SIZES } from './exchangeBrowser.mjs'
import { CASES, REPORT_TEXT } from './exchangeCaseFakes.mjs'

test('the framed report and its open window copy the whole document, and Share downloads real files', async () => {
  const problems = []
  for await (const { page, show, resize, readStyles } of browserSession(SIZES[0], problems)) {
    await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: async text => { window.copied = text } },
    }))
    for (const size of SIZES) {
      await resize(size)
      await show(CASES.document, size)
      const card = page.getByTestId('chat2-document')
      await card.getByTestId('chat2-document-lines').waitFor()
      assert.deepEqual((await readStyles('boxes')).boxes, [])
      assert.deepEqual(await readStyles('findings'), [])
      assert.ok(await card.evaluate(el => ['Top', 'Right', 'Bottom', 'Left'].every(side =>
        parseFloat(getComputedStyle(el)[`border${side}Width`]) > 0)), 'the report has a frame')
      for (const surface of [card, page.getByTestId('history-open')]) {
        if (surface !== card) await card.getByTestId('chat2-open').click()
        await page.evaluate(() => { window.copied = null })
        await surface.getByRole('button', { name: 'Copy', exact: true }).click()
        await page.waitForFunction(() => window.copied !== null)
        assert.equal(await page.evaluate(() => window.copied), REPORT_TEXT)
        for (const format of ['PDF', 'JPG']) {
          await surface.getByRole('button', { name: 'Share', exact: true }).click()
          const [download] = await Promise.all([
            page.waitForEvent('download'),
            page.getByTestId('chat2-share-' + format.toLowerCase()).click(),
          ])
          await page.getByTestId('chat2-share-menu').waitFor({ state: 'detached' })          // saved: the menu is done
          assert.equal(download.suggestedFilename(), CASES.document.setup.results.r1.title + '.' + format.toLowerCase())
          const bytes = await readFile(await download.path())
          assert.ok(bytes.length > 1000)
          assert.equal(bytes.subarray(0, 2).toString('hex'), format === 'PDF' ? '2550' : 'ffd8')
        }
      }
      await page.getByTestId('history-open').getByRole('button', { name: 'Share', exact: true }).click()
      await page.getByTestId('chat2-share-link-note').waitFor()
      await page.keyboard.press('Escape')
      await page.getByTestId('chat2-share-menu').waitFor({ state: 'detached' })
      assert.ok(await page.getByTestId('history-open').isVisible())
    }
  }
  assert.deepEqual(problems, [])
})
