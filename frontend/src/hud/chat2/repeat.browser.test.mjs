import test from 'node:test'
import assert from 'node:assert/strict'
import { join } from 'node:path'
import { browserSession } from './exchangeBrowser.mjs'
import { ev, received } from './eventFakes.mjs'

const ask = 'Write a detailed test plan for a drop test of the enclosure.'
const plan = 'Enclosure drop test plan\n\nMark each sample. Photograph all faces before the drop. Inspect the seams and check the latch after each impact.'
const full = 'Revised drop test plan\n\n1. Label each enclosure and photograph its seams.\n2. Drop each sample onto a different face.\n3. Inspect for cracks and check the latch.\n4. Log the damage and attach the photos.'
const turn = (seq, id, message, text, notes = []) => [
  received(seq, id, message),
  ev(seq + 1, 'answer.committed', id, { kind: 'answer', text, notes, reply_to_seq: seq }),
  ev(seq + 2, 'request.state', id, { state: 'answered' }),
]
const original = turn(1, 'plan', ask, plan)
const repeated = [...original, ...turn(4, 'again', ask, 'The drop test plan is above. What would you like to change?', [{ repeat: 'same' }])]
const unclear = [...original, ...turn(4, 'side', 'How many samples?', 'Use a separate sample for each impact.'),
  ...turn(7, 'which', 'Can you redo that part?', 'Which reply should I rewrite?', [{ which: ['side', 'plan'] }])]

test('repeat and clarification buttons send the selected request from the transcript', async () => {
  const problems = []
  for await (const { page, show } of browserSession({ width: 1366, height: 768 }, problems)) {
    for (const [width, height] of [[1366, 768], [390, 844], [1920, 1080]]) {
      await page.setViewportSize({ width, height })
      const draw = async frames => {
        await page.reload()
        await show({ frames, setup: { replyOnSend: full }, mark: { testid: 'chat2-answer-text' } }, { width, height, phone: width === 390 })
        await page.evaluate(() => document.fonts.ready)
      }
      const shot = async stage => {
        assert.doesNotMatch(await page.locator('body').innerText(), /\[\[(repeat|which|main):/)
        if (process.env.KALMEX_EXCHANGE_SHOTS) await page.screenshot({
          path: join(process.env.KALMEX_EXCHANGE_SHOTS, stage + width + '.png'), animations: 'disabled' })
      }
      const button = name => page.getByRole('button', { name })
      const fits = async control => {
        await control.waitFor()
        const box = await control.boundingBox()
        assert.ok(box.x >= 0 && box.x + box.width <= width && box.y >= 0 && box.y + box.height <= height, JSON.stringify(box))
        assert.ok(await control.evaluate(el => el.scrollWidth <= el.clientWidth + 1))
      }
      await draw(repeated)
      const write = button(/^Write it again$/)
      await fits(write)
      await shot('repeat')
      // the transcript scrolls to each new reply: a press waits until the button has stopped moving
      const still = async control => {
        let last = null
        for (let i = 0; i < 50; i += 1) {
          const box = JSON.stringify(await control.boundingBox())
          if (box === last) return
          last = box
          await page.waitForTimeout(100)
        }
        assert.fail('the button kept moving')
      }
      for (const count of [1, 2]) {
        await still(write)
        await write.click()
        await page.getByTestId('chat2-answer-text').filter({ hasText: 'Revised drop test plan' }).nth(count - 1).waitFor()
        assert.deepEqual(await page.evaluate(() => window.__regenerations), Array(count).fill('again'))
        if (count === 1) await shot('fresh')
      }
      await draw(unclear)
      // a row is called by its own words; the start of the answer it means stands in it and describes it, for it is not Kalmex's word
      const latest = button(/^Latest reply$/)
      const main = button(/^Main work$/)
      const described = control => control.evaluate(el => document.getElementById(el.getAttribute('aria-describedby')).textContent)
      await fits(latest)
      await fits(main)
      assert.match(await described(latest), /Use a separate sample/)
      assert.match(await described(main), /Enclosure drop test plan/)
      await shot('choices')
      await (width === 390 ? latest : main).click()
      await page.waitForFunction(() => window.__regenerations?.length)
      assert.deepEqual(await page.evaluate(() => window.__regenerations), [width === 390 ? 'side' : 'plan'])
    }
  }
  assert.deepEqual(problems, [])
})
