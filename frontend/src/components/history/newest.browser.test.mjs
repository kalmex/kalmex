// A saved chat opens at its newest message, and the older ones come in above it without moving what is read.
import test from 'node:test'
import assert from 'node:assert/strict'
import { browserSession } from '../../hud/chat2/exchangeBrowser.mjs'
import { limit } from '../../testLimit.mjs'

const cid = '12345678-1234-4000-8000-123456789abc'
const turns = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => from + i).flatMap(n => [
  { id: `q${n}`, turn_id: `t${n}`, role: 'user', mine: true, content: `Question ${n} about the shop` },
  { id: `a${n}`, turn_id: `t${n}`, role: 'assistant', complete: true, content: `Answer ${n}. ` + 'The shop opens at eight and closes at six. '.repeat(4) }])

for (const [name, size] of [['computer', { width: 1280, height: 720 }], ['phone', { width: 390, height: 844 }]]) {
  test(`a saved chat opens at its newest message, on the ${name}`, { timeout: limit(90000) }, async () => {
    const problems = []
    for await (const { page } of browserSession(size, problems, { fixturePath: '/home-layout-test.html' })) {
      const asked = []
      await page.route('**/history/threads/**', route => {
        const url = new URL(route.request().url()), before = url.searchParams.get('before')
        if (!url.pathname.endsWith('/messages')) return route.fulfill({ json: { id: cid, can_write: true, title: 'Opening hours', message_count: 80 } })
        asked.push(before)
        return route.fulfill({ json: before ? { messages: turns(1, 20), next_before: null } : { messages: turns(21, 40), next_before: 'older' } })
      })
      await page.evaluate(({ cid, phone }) => {
        window.history.replaceState(null, '', '/history?thread=' + cid)
        window.__show({ frames: [], phone, theme: 'dark', setup: { history: cid } })
      }, { cid, phone: name === 'phone' })
      const seen = text => page.getByText(text, { exact: true }).evaluate(el => { const r = el.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight })
      await page.getByText('Question 40 about the shop', { exact: true }).waitFor()
      await page.waitForTimeout(400)
      assert.equal(await seen('Question 40 about the shop'), true, 'the newest message is on the screen')
      assert.deepEqual(asked, [null], 'and the older ones were not asked for')
      // scrolled up, the older page comes in above, and the message that was read stays where it was
      const top = () => page.getByText('Question 21 about the shop', { exact: true }).evaluate(el => Math.round(el.getBoundingClientRect().top))
      await page.getByText('Question 21 about the shop', { exact: true }).evaluate(el => el.scrollIntoView({ block: 'center' }))
      await page.waitForTimeout(50)
      const was = await top()
      await page.getByText('Question 20 about the shop', { exact: true }).waitFor({ state: 'attached' })
      assert.equal(asked.length, 2)
      assert.ok(Math.abs(await top() - was) < 4, `moved from ${was} to ${await top()}`)
    }
    assert.deepEqual(problems, [])
  })
}
