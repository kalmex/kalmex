import test from 'node:test'
import assert from 'node:assert/strict'
import { timedExchangeFile } from './exchangeFileBudget.mjs'
import { boxesDrawn, browserSession } from './exchangeBrowser.mjs'
import { ev, received } from './eventFakes.mjs'
import { PHONE } from '../../shell/phone.js'
import { CASES, KEEP_CASE } from './exchangeCaseFakes.mjs'
import { limit } from '../../testLimit.mjs'

const timeout = limit(280000)
test('no exchange draws an extra box in either layout (computed styles, real browser)', { timeout },
  timedExchangeFile(import.meta.url, timeout, async () => {
    const findings = await boxesDrawn()
    assert.deepEqual(findings, [], JSON.stringify(findings, null, 2))
  }))

test('the reply controls have names and a keyboard path, a seen result stays dismissed in both tabs and on reload', async () => {
  const problems = []
  const size = { width: 1366, height: 768 }
  for await (const { page, show } of browserSession(size, problems)) {
    await show(CASES.words, size)
    for (const name of ['copy', 'share', 'why']) {
      const control = page.getByTestId('chat2-' + name)
      const label = await control.getAttribute('aria-label')
      assert.ok(label)
      assert.equal(await control.getAttribute('title'), label)
    }
    const dot = page.getByTestId('chat2-why')
    const box = await dot.boundingBox()
    assert.ok(box.width >= 44 && box.height >= 44)
    assert.equal(await page.getByTestId('chat2-cost').count(), 0)
    assert.equal(await page.getByTestId('chat2-model').count(), 0)
    await dot.press('Enter')
    await page.getByTestId('chat2-model').waitFor()
    await page.getByTestId('chat2-cost').waitFor()
    await page.keyboard.press('Escape')
    await page.getByTestId('chat2-why-popover').waitFor({ state: 'hidden' })
    await show(CASES.late, size)
    const second = await page.context().newPage()
    await second.goto(page.url())
    await second.waitForFunction(() => !!window.__show)
    await second.evaluate(frames => window.__show({ frames }), CASES.late.frames)
    await second.getByTestId('chat2-jump').waitFor()
    await page.bringToFront()
    await page.getByTestId('chat2-jump').click()
    await page.locator('#chat2-request-q1 [data-testid="chat2-answer"]').waitFor()
    await page.waitForFunction(() => document.activeElement?.id === 'chat2-request-q1')
    for (const tab of [page, second]) await tab.getByTestId('chat2-late-notice').waitFor({ state: 'detached' })
    await page.reload()
    await show({ ...CASES.late, mark: { testid: 'chat2-answer' } }, size)
    assert.equal(await page.getByTestId('chat2-late-notice').count(), 0)
  }
  assert.deepEqual(problems, [])
})

test('the transcript fills the free height clear of the HUD controls and orb', async () => {
  const problems = []
  const options = { fixturePath: '/home-layout-test.html', launchArgs: ['--disable-webgl'] }
  for await (const { page, readStyles } of browserSession({ width: 1920, height: 1080 }, problems, options)) {
    for (const [width, height] of [[1920, 1080], [1366, 768], [1024, 420], [768, 768], [375, 812]]) {
      await page.setViewportSize({ width, height })
      await page.evaluate(([frames, query]) => window.__show({ frames, chat: true, phone: matchMedia(query).matches }), [CASES.words.frames, PHONE])
      await page.getByTestId('chat2-answer-text').first().waitFor()
      const result = await readStyles('transcript')
      // the log fills the free height; its rows sit on the composer and grow upward: a short chat keeps its
      // newest row within 24px of the composer and its first row inside the log, a long one fills the log to its top edge
      assert.ok(result.hasHUD && Math.abs(result.start) < 1 && Math.abs(result.end) < 1 && result.anchor >= 0 && result.anchor <= 24
        && (result.overflows || result.first >= 0), JSON.stringify({ width, result }))
      if (width === 1920) assert.ok(!result.overflows && result.first > 100, 'a short chat on a tall screen stays by the composer: ' + JSON.stringify(result))
      assert.deepEqual(result.collisions, [], String(width))
    }
    await page.setViewportSize({ width: 1366, height: 768 })
    await page.evaluate(({ frames, setup }) => window.__show({ frames, setup, chat: true }), KEEP_CASE)
    await page.getByTestId('chat2-document').waitFor()
    await page.locator('[data-hud="transcript"]').evaluate(async log => {
      await document.fonts.ready
      const range = document.createRange()
      range.selectNodeContents(log.querySelector('[data-hud="msg-text"]'))
      const line = range.getClientRects()[0]
      log.dispatchEvent(new WheelEvent('wheel'))
      log.scrollTop += line.top + line.height / 2
    })
    await page.waitForFunction(() => document.querySelector('[data-hud="transcript"]').scrollTop > 0)
    const cuts = async () => (await readStyles('findings')).filter(line => line.includes('cut at the top edge'))
    assert.deepEqual(await cuts(), [])
    await page.locator('[data-hud="transcript"]').evaluate(log => { log.style.maskImage = 'none' })
    assert.ok((await cuts()).length, 'a clipped line without the fade must still fail at the screen edge')
  }
  assert.deepEqual(problems, [])
})

test('one press answers the rule change on desktop and phone, replay restores the server decision', async () => {
  const problems = []
  for await (const { page, show } of browserSession({ width: 1366, height: 768 }, problems)) {
    for (const [width, height] of [[1366, 768], [390, 844]]) {
      const size = { width, height, phone: width === 390 }
      await page.setViewportSize({ width, height })
      const question = { ...CASES.replaceRule, setup: { replyOnSend: 'Decision recorded.' } }
      await page.reload()
      await show(question, size)
      const row = page.getByTestId('chat2-answer').first()
      const confirm = row.getByRole('button', { name: 'Confirm', exact: true })
      const keep = row.getByRole('button', { name: 'Keep', exact: true })
      assert.equal(await confirm.count(), 1)
      assert.equal(await keep.count(), 1)
      assert.match(await row.innerText(), /Five sentences/)
      const text = await row.getByTestId('chat2-answer-text').boundingBox()
      for (const button of [confirm, keep]) {
        const box = await button.boundingBox()
        assert.ok(box.y >= text.y + text.height - 1 && box.x >= 0 && box.x + box.width <= width && box.y + box.height <= height)
      }
      const accept = !size.phone
      await (accept ? confirm : keep).click()
      await page.waitForFunction(() => window.__confirmation)
      assert.deepEqual(await page.evaluate(() => window.__confirmation), { question: 'q1', kind: 'style_confirm', accept })
      await confirm.waitFor({ state: 'detached' })
      await page.reload()
      await show({ ...question, frames: [...question.frames, received(5, 'q2', accept ? 'Confirm' : 'Keep'),
        ev(6, 'answer.committed', 'q2', { kind: 'answer', text: 'Decision recorded.', reply_to_seq: 5 })] }, size)
      assert.equal(await confirm.count(), 0)
      assert.equal(await keep.count(), 0)
    }
  }
  assert.deepEqual(problems, [])
})
