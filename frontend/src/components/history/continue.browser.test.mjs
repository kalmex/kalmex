import test from 'node:test'
import assert from 'node:assert/strict'
import { join } from 'node:path'
import { KEEP_CASE } from '../../hud/chat2/exchangeCaseFakes.mjs'
import { browserSession } from '../../hud/chat2/exchangeBrowser.mjs'
import { ev, received } from '../../hud/chat2/eventFakes.mjs'

const cid = '12345678-1234-4000-8000-123456789abc'
const thread = '/history/threads/' + cid
const question = 'What time does the bakery open?'
const answer = 'The bakery opens at eight.'
const frames = [
  received(1, 'earlier', question),
  ev(2, 'answer.committed', 'earlier', { kind: 'answer', text: answer }),
  ev(3, 'request.state', 'earlier', { state: 'answered' }),
]
const desktop = { width: 1440, height: 900 }
const phone = { width: 390, height: 844 }

test('History recovers silently, offers manual retry, and continues the selected chat', async () => {
  const problems = []
  for await (const { page } of browserSession(desktop, problems, { fixturePath: '/home-layout-test.html' })) {
    let failures = 1, calls = 0
    await page.route('**/history/threads/**', route => {
      const url = new URL(route.request().url())
      if (url.pathname === thread && !url.search) {
        calls++
        if (calls <= failures) return route.fulfill({ status: 503, json: {} })
      }
      if (url.pathname === thread + '/messages') return route.fulfill({ json: { messages: [
        { id: 'm1', turn_id: 'earlier', role: 'user', mine: true, content: question },
        { id: 'm2', turn_id: 'earlier', role: 'assistant', complete: true, content: answer },
      ], next_before: null } })
      return route.fulfill({ json: { id: url.pathname.split('/').pop(), can_write: true, title: 'Bakery hours', message_count: 2 } })
    })
    const button = name => page.getByRole('button', { name, exact: true })
    const next = button('Continue this chat')
    const shot = async name => {
      await page.evaluate(() => document.fonts.ready)
      if (process.env.KALMEX_HISTORY_SHOTS) await page.screenshot({ path: join(process.env.KALMEX_HISTORY_SHOTS, name + '.png') })
    }
    const open = async size => {
      await page.setViewportSize(size)
      await page.evaluate(({ frames, cid, phone }) => {
        window.history.replaceState(null, '', '/history?thread=' + cid)
        window.__show({ frames, phone, theme: 'dark', setup: { history: cid, replyOnSend: 'Yes, on Saturday too.' } })
      }, { frames, cid, phone: size === phone })
    }
    await page.evaluate(() => {
      window.alerts = []
      new MutationObserver(() => {
        for (const el of document.querySelectorAll('[role=alert]')) window.alerts.push(el.innerText)
      }).observe(document.body, { childList: true, subtree: true })
    })
    await open(desktop)
    await next.waitFor()
    assert.equal(calls, 2)
    assert.deepEqual(await page.evaluate(() => window.alerts), [])
    await shot('desktop')
    await next.click()
    await page.getByTestId('chat2-answer').getByText(answer).waitFor()
    assert.equal(new URL(page.url()).pathname, '/chat')
    calls = 0
    failures = 2
    await open(phone)
    await button('Try again').waitFor()
    assert.equal(calls, 2)
    const alert = page.getByRole('alert')
    assert.match(await alert.innerText(), /This chat could not be opened/)
    assert.equal(await alert.getByRole('button').count(), 1)
    // opened by its address: nothing was open before it, so there is only X
    assert.ok(await page.locator('[data-k-close]').isVisible())
    assert.equal(await page.locator('[data-k-back]').count(), 0)
    await shot('retry')
    await button('Try again').click()
    await next.waitFor()
    assert.equal(calls, 3)
    await shot('phone')
    await next.click()
    await page.getByTestId('chat2-answer').getByText(answer).waitFor()
    assert.equal(new URL(page.url()).pathname, '/chat')
    const input = page.getByTestId('chat2-input')
    await input.fill('On Saturday too?')
    await input.press('Enter')
    await page.getByText('Yes, on Saturday too.', { exact: true }).waitFor()
    const sent = await page.evaluate(() => window.sentMessages)
    assert.equal(sent.length, 1)
    assert.equal(sent[0].path, '/brain/v2/chats/' + cid + '/requests')
    assert.equal(sent[0].body.message, 'On Saturday too?')
    await shot('continued')

    let listCalls = 0
    await page.route('**/history/threads?*', route => {
      listCalls++
      return listCalls <= 2 ? route.fulfill({ status: 503, json: {} }) : route.fulfill({
        json: { threads: [{ id: cid, title: 'Bakery hours', can_write: true }], next_offset: null },
      })
    })
    await page.getByTestId('phone-chats').click()
    await button('Try again').waitFor()
    assert.equal(listCalls, 2)
    await shot('chats-retry')
    await button('Try again').click()
    await page.locator('[data-thread]').first().waitFor()
    assert.equal(listCalls, 3)

    let results = 0
    await page.route('**/history/results/r1', route => {
      results++
      return results > 1 && results < 4 ? route.fulfill({ status: 503, json: {} })
        : route.fulfill({ json: KEEP_CASE.setup.results.r1 })
    })
    await page.evaluate(({ frames, cid }) => {
      window.history.replaceState(null, '', '/chat?open=' + cid)
      window.__show({ frames, phone: true, theme: 'dark', setup: { history: cid } })
    }, { frames: KEEP_CASE.frames, cid })
    await page.locator('[data-testid="chat2-document"][data-read="open"]').waitFor()
    await page.getByTestId('chat2-open').click()
    const dialog = page.getByTestId('history-open')
    await dialog.getByRole('button', { name: 'Try again' }).waitFor()
    assert.equal(results, 3)
    await shot('document-retry')
    await dialog.getByRole('button', { name: 'Try again' }).click()
    await page.getByTestId('chat2-document-text').waitFor()
    assert.equal(results, 4)

    for (const status of [403, 404]) {
      let refused = 0
      await page.route('**' + thread, route => {
        refused++
        return route.fulfill({ status, json: {} })
      })
      await page.route('**/chats/trash', route => route.fulfill({ json: status === 404 ? [{ id: cid }] : [] }))
      await open(phone)
      await page.locator('[data-outcome="' + (status === 404 ? 'trashed' : 'not_found') + '"]').waitFor()
      assert.equal(refused, 1)
      assert.equal(await button('Try again').count(), 0)
      assert.equal(await next.count(), 0)
      if (status === 404) await shot('trash')
    }
  }
  assert.deepEqual(problems, [])
})
