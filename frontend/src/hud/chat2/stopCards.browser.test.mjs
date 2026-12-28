import assert from 'node:assert/strict'
import test from 'node:test'
import { join } from 'node:path'
import { ev } from './eventFakes.mjs'
import { browserSession } from './exchangeBrowser.mjs'
import { CASES } from './exchangeCaseFakes.mjs'

const closed = [
  ev(8, 'work.state', 'q1', { work_item_id: 'w1', state: 'stopped', stopping: true, reason_code: 'forgotten' }),
  ev(9, 'approval.decided', 'q1', { work_item_id: 'w1', approval_id: 'a1', state: 'expired',
    closed_reason: 'forgotten', reason_code: 'work_closed' }),
  ev(10, 'request.state', 'q1', { state: 'stopped' }),
]

test('stop closes the approval on each open screen and replay cannot restore forgotten words', async () => {
  const problems = []
  const shots = process.env.KALMEX_CARD_SHOTS
  for (const size of [{ width: 390, height: 844, phone: true }, { width: 1366, height: 768 }, { width: 1920, height: 1080 }]) {
    for await (const { page, show } of browserSession(size, problems, { clock: false })) {
      await show({ ...CASES.approval, setup: { liveFrames: true } }, size)
      const pending = page.getByTestId('chat2-approval')
      await pending.waitFor()
      if (shots) await page.screenshot({ path: join(shots, size.width + '-before.png') })
      await page.evaluate(batch => window.__pushChatFrames(batch), closed)
      const outcome = page.getByTestId('chat2-approval-outcome')
      await outcome.waitFor({ timeout: 5000 })
      assert.equal(await pending.count(), 0)
      assert.equal(await outcome.innerText(), 'This approval closed without action.')
      assert.doesNotMatch(await page.locator('body').innerText(), /dana@example.com|Send the offer/)
      if (shots) await page.screenshot({ path: join(shots, size.width + '-after.png') })
      await show({ frames: [...CASES.approval.frames, ...closed, ev(11, 'approval.opened', 'q1',
        { approval_id: 'a1', title: 'Send the offer' })], mark: { testid: 'chat2-approval-outcome' } }, size)
      assert.equal(await pending.count(), 0)
      assert.doesNotMatch(await page.locator('body').innerText(), /Send the offer/)
    }
  }
  assert.deepEqual(problems, [])
})
