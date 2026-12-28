import test from 'node:test'
import assert from 'node:assert/strict'
import { join } from 'node:path'
import { browserSession } from './exchangeBrowser.mjs'
import { ev, received } from './eventFakes.mjs'

const frames = ['other', 'first', 'second'].flatMap((id, i) => {
  const seq = i * 3 + 1
  return [received(seq, id, 'Show the latest order.', { author_id: i ? 'p1' : 'p2' }),
    ev(seq + 1, 'answer.committed', id, { kind: 'answer', text: 'Order received.', reply_to_seq: seq }),
    ev(seq + 2, 'request.state', id, { state: 'answered' })]
})

test('one press from chat or Settings opens the picker, all exchanges follow the saved picture', async () => {
  const problems = []
  for await (const { page } of browserSession({ width: 1440, height: 900 }, problems,
    { fixturePath: '/home-layout-test.html', launchArgs: ['--disable-webgl'] })) {
    const [first, second] = await page.evaluate(() => ['red', 'blue'].map(color => {
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 128
      const context = canvas.getContext('2d')
      context.fillStyle = color
      context.fillRect(0, 0, 128, 128)
      return canvas.toDataURL('image/jpeg')
    }))
    const bytes = data => Buffer.from(data.split(',')[1], 'base64')
    const writes = []
    let picture = null
    let colleague = null
    await page.route('**/profile/picture?person_id=p2', route => {
      assert.equal(route.request().method(), 'GET')
      return route.fulfill({ json: { picture: colleague } })
    })
    await page.route('**/profile/picture', route => {
      const req = route.request()
      if (req.headers()['x-kalmex-workspace'] !== 'w1' || req.headers().authorization !== 'Bearer fixture') {
        problems.push('missing scope')
      }
      if (req.method() !== 'GET') writes.push(req.method())
      if (req.method() === 'PUT') {
        const normalized = [first, second].find(data => bytes(data).equals(req.postDataBuffer()))
        if (!normalized) return route.fulfill({ status: 422, json: {} })
        picture = normalized
      }
      if (req.method() === 'DELETE') picture = null
      return route.fulfill({ json: { picture } })
    })
    const chat = page.getByTestId('chat2-request').locator('[data-user-picture]')
    const settings = page.getByTestId('settings-window')
    const upload = async (button, buffer) => {
      // An intentional retry follows the kit's short duplicate-press guard.
      await button.and(page.locator(':not(.is-pressed):enabled')).waitFor()
      const [picker] = await Promise.all([page.waitForEvent('filechooser'), button.click()])
      await picker.setFiles({ name: 'photo.jpg', mimeType: 'image/jpeg', buffer })
    }
    const draw = phone => page.evaluate(args => window.__show(args), { chat: true, phone, setup: { profile: true }, frames })
    for (const width of [1440, 390]) {
      colleague = null
      writes.length = 0
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 })
      await draw(width === 390)
      assert.ok((await chat.last().locator('.k-ico').boundingBox()).width >= 28)
      if (process.env.KALMEX_PROFILE_SHOTS) await page.screenshot({
        path: join(process.env.KALMEX_PROFILE_SHOTS, 'profile-outline-' + width + '.png'), animations: 'disabled' })
      await upload(chat.last(), Buffer.alloc(2 * 1024 * 1024 + 1))
      await page.getByText('Choose a picture up to 2 MB.').first().waitFor()
      assert.deepEqual(writes, [])
      await upload(chat.last(), Buffer.from('not a jpeg'))
      await page.getByText('Choose a valid JPEG, PNG or WebP picture.').first().waitFor()
      await upload(chat.last(), bytes(first))
      await chat.locator('img').nth(1).waitFor()
      assert.equal(await chat.count(), 2)
      assert.equal(await page.locator('[data-other-person] .k-ico').count(), 1)
      assert.ok(await chat.locator('img').evaluateAll((imgs, src) => imgs.every(img =>
        img.src === src && img.width === img.height && getComputedStyle(img).borderRadius === '50%'), first))
      colleague = second
      await draw(width === 390)
      await chat.locator('img').nth(1).waitFor()
      const other = page.locator('[data-other-person] img')
      await other.waitFor()
      assert.equal(await other.getAttribute('src'), second)
      assert.equal(await other.locator('xpath=ancestor::button').count(), 0)
      if (width === 1440) await page.getByTestId('overview-lamp').click()
      await page.getByTestId('business-switcher').click()
      if (!await page.getByTestId('open-settings').isVisible()) await page.locator('[data-places="settings"] > button').click()
      await page.getByTestId('open-settings').click()
      await upload(settings.locator('button').filter({ hasText: 'Replace picture' }), bytes(second))
      await settings.locator('img[src="' + second + '"]').waitFor()
      if (process.env.KALMEX_PROFILE_SHOTS) await page.screenshot({
        path: join(process.env.KALMEX_PROFILE_SHOTS, 'profile-' + width + '.png'), animations: 'disabled' })
      await settings.getByRole('button', { name: 'Remove picture' }).click()
      await settings.getByText('Upload picture').waitFor()
      assert.deepEqual(writes, ['PUT', 'PUT', 'PUT', 'DELETE'])
      assert.equal(picture, null)
      await draw(width === 390)
      await chat.nth(1).waitFor()
      assert.equal(await chat.locator('img').count(), 0)
    }
  }
  assert.deepEqual(problems, [])
})
