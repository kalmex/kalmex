// The chosen model can not be used and another one answers, on the real chat screen: the composer names both, and one
// press makes the model that answers the person's choice. The line under the answers says it once, with the same press.
import test from 'node:test'
import assert from 'node:assert/strict'
import { browserSession } from './exchangeBrowser.mjs'

const SAVE = ['PUT', '/models/mine/conversation', { model: 'gpt-6.2-sol' }]
const puts = (page) => page.evaluate(() => window.__calls.filter(([method]) => method === 'PUT'))

for (const [name, size] of [['computer', { width: 1280, height: 800 }], ['phone', { width: 390, height: 844 }]]) {
  const open = (work) => async () => {
    const problems = []
    const fixturePath = `/model-selector-test.html?scenario=refused${name === 'phone' ? '&chat=phone' : ''}`
    for await (const { page } of browserSession(size, problems, { fixturePath })) {
      const shot = async (what) => process.env.KALMEX_SHOTS && page.screenshot({ path: `${process.env.KALMEX_SHOTS}/instead-${name}-${what}.png` })
      await page.getByText('Six.').waitFor()
      await page.getByTestId('chat-model-instead').waitFor()
      await work(page, x => page.getByTestId(x), shot)
    }
    assert.deepEqual(problems, [])
  }

  test(`the composer names the chosen model and the one that answers, and keeps it with one press, on the ${name}`, open(async (page, id, shot) => {
    assert.equal(await id('chat-model').innerText(), 'Claude Sonnet 5.5')
    assert.equal(await id('chat-model-instead').innerText(), 'GPT 6.2 Sol answers now')
    for (const part of ['chat-model', 'chat-model-instead', 'chat2-send']) {
      const box = await id(part).boundingBox()
      assert.ok(box.x >= 0 && box.x + box.width <= size.width, `${part} stands inside the screen`)
    }
    assert.ok(await id('chat-model').locator('.k-in > :last-child').evaluate(el => el.scrollWidth <= el.clientWidth), 'the chosen name is whole')
    await shot('composer')
    await id('chat-model').click()
    await id('chat-model-popover').waitFor()
    assert.match(await id('chat-model-instead-note').innerText(),
      /Claude Sonnet 5\.5 cannot be used now \(its AI account has reached its limit\)\. GPT 6\.2 Sol answers now\./)
    assert.equal(await page.locator('[data-kind="conversation"] [aria-pressed="true"], [data-kind="conversation"] [aria-checked="true"]').count(), 0,
      'the model that only answers does not look chosen')
    await shot('menu')
    await id('chat-model-from-now').click()
    await id('chat-model-instead').waitFor({ state: 'detached' })
    assert.equal(await id('chat-model').innerText(), 'GPT 6.2 Sol')
    assert.deepEqual(await puts(page), [SAVE])
    await shot('kept')
  }))

  test(`the line stands once under the answers, with the same one press, on the ${name}`, open(async (page, id, shot) => {
    assert.equal(await id('chat2-request').count(), 3)
    assert.equal(await id('chat2-dropped').count(), 1)
    assert.equal(await id('chat2-handover').count(), 0)
    const first = id('chat2-request').first()
    assert.equal(await first.getByTestId('chat2-dropped').innerText(),
      'Your choice Claude Sonnet 5.5 cannot be used now (its AI account has reached its limit). Answered with GPT 6.2 Sol.')
    await first.scrollIntoViewIfNeeded()
    await shot('line')
    await first.getByTestId('chat2-from-now').click()
    await first.getByText('Saved. GPT 6.2 Sol answers from now on.').waitFor()
    await id('chat-model-instead').waitFor({ state: 'detached' })
    assert.equal(await id('chat2-from-now').count(), 0)
    assert.deepEqual(await puts(page), [SAVE])
    await shot('line-kept')
  }))
}

test('the model that answers can be picked from the list too', async () => {
  const problems = []
  for await (const { page } of browserSession({ width: 1280, height: 800 }, problems, { fixturePath: '/model-selector-test.html?scenario=refused' })) {
    await page.getByTestId('chat-model-instead').waitFor()
    await page.getByTestId('chat-model').click()
    await page.locator('[data-kind="conversation"] [data-model="gpt-6.2-sol"]').click()
    await page.getByTestId('chat-model-instead').waitFor({ state: 'detached' })
    assert.deepEqual(await puts(page), [['PUT', '/models/chats/chat-1/conversation', { model: 'gpt-6.2-sol' }]])
  }
  assert.deepEqual(problems, [])
})
