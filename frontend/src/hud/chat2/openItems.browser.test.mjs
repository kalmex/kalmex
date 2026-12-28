import assert from 'node:assert/strict'
import test from 'node:test'
import { join } from 'node:path'
import { ev, received } from './eventFakes.mjs'
import { browserSession } from './exchangeBrowser.mjs'

const frames = [
  received(1, 'earlier', 'Are you there?'),
  ev(2, 'answer.committed', 'earlier', { kind: 'answer', text: 'Yes.' }),
  ev(3, 'request.state', 'earlier', { state: 'answered' }),
]
const since_at = new Date(Date.now() - 86400000).toISOString()
const openItems = {
  items: [
    { id: 'a1', chat_id: 'c2', request_id: 'q1', kind: 'approval', title: 'Email to Dana', since_at },
    { id: 'w2', chat_id: 'c3', request_id: 'q2', kind: 'question', since_at },
  ],
  more: 38,
}

async function sendStop(session, size, options = {}) {
  const { page, show } = session
  await show({ frames, mark: { testid: 'chat2-answer' }, setup: {
    openItems, replyOnSend: 'Stopped. Nothing else will run.', ...options,
  } }, size)
  const input = page.getByTestId('chat2-input')
  await input.fill('stop')
  await input.press('Enter')
  const response = page.getByText('Stopped. Nothing else will run.', { exact: true })
  await response.waitFor()
  return response
}

for (const size of [{ width: 1366, height: 768 }, { width: 375, height: 812, phone: true }]) {
  test(`a short urgent reply finishes before one dismissible line at ${size.width}x${size.height}`, async () => {
    const problems = []
    for await (const session of browserSession(size, problems, { clock: false })) {
      const response = await sendStop(session, size)
      const line = session.page.getByTestId('chat2-open-items')
      await line.waitFor()
      assert.equal(await line.count(), 1)
      assert.match(await line.innerText(), /Waiting for you:/)
      assert.doesNotMatch(await line.innerText(), /Email to Dana/, 'a card of another chat stands beside the chat, not in it')
      assert.match(await line.innerText(), /and 38 more/)
      const answerBox = await response.boundingBox()
      const reminderBox = await line.boundingBox()
      assert.ok(reminderBox.y >= answerBox.y + answerBox.height)
      assert.ok(reminderBox.x >= 0 && reminderBox.x + reminderBox.width <= size.width)
      if (process.env.KALMEX_OPEN_ITEMS_SHOTS) {
        await session.page.screenshot({ path: join(process.env.KALMEX_OPEN_ITEMS_SHOTS, `${size.width}x${size.height}.png`) })
      }
      await line.getByRole('button', { name: 'Dismiss reminder' }).click()
      await line.filter({ hasText: /Dismissed .+\d+:\d+/ }).waitFor()
      assert.equal(await line.getByRole('button').count(), 0)
    }
    assert.deepEqual(problems, [])
  })
}

test('failed or slow reminder reads leave the committed answer alone', async () => {
  const problems = []
  const size = { width: 375, height: 812, phone: true }
  for await (const session of browserSession(size, problems, { clock: false })) {
    for (const option of ['reminderFailure', 'reminderSlow']) {
      await sendStop(session, size, { [option]: true })
      await session.page.waitForTimeout(600)
      assert.equal(await session.page.getByTestId('chat2-open-items').count(), 0)
    }
  }
  assert.deepEqual(problems, [])
})

test('a saved answer survives opening and reload and lists only actionable Open buttons', async () => {
  const problems = []
  const size = { width: 390, height: 844, phone: true }
  for await (const { page, show } of browserSession(size, problems, { clock: false })) {
    const sourcesByChat = {}
    const items = openItems.items.map(item => {
      sourcesByChat[item.chat_id] = [
        received(1, item.request_id, 'Original request'),
        ev(2, 'answer.committed', item.request_id, { kind: 'answer', text: 'Here is the card.' }),
        ev(3, 'request.state', item.request_id, { state: 'answered' }),
      ]
      return { ...item, status: 'waiting' }
    })
    const draw = listed => show({ frames, mark: { testid: 'chat2-answer' }, setup: {
      sourcesByChat, openItems, deliveries: { earlier: { items, listed, more: listed ? 0 : 38 } },
    } }, size)
    const line = page.getByTestId('chat2-open-items')
    const visit = async (link, item) => {
      await link.click()
      const target = page.locator('#chat2-request-' + item.request_id)
      await target.getByTestId('chat2-return').click({ timeout: 5000 })
    }
    await draw(false)
    await visit(line.getByRole('link').first(), items[1])         // the card stands beside the chat
    await line.filter({ hasText: 'Waiting for you' }).waitFor({ timeout: 5000 })
    await page.reload()
    await draw(false)
    await line.filter({ hasText: 'and 38 more' }).waitFor({ timeout: 5000 })
    await draw(true)
    const actions = page.getByTestId('chat2-open-item')
    await actions.nth(1).waitFor({ timeout: 5000 })
    assert.equal(await actions.count(), 2)
    for (const [index, item] of items.entries()) await visit(actions.nth(index), item)
    items[0].status = 'approved'
    await draw(true)
    await page.getByText('Approved', { exact: true }).waitFor({ timeout: 5000 })
    assert.equal(await actions.count(), 1)
  }
  assert.deepEqual(problems, [])
})
