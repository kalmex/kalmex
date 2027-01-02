import test from 'node:test'
import assert from 'node:assert/strict'
import { join } from 'node:path'
import { browserSession } from './exchangeBrowser.mjs'
import { CASES } from './exchangeCaseFakes.mjs'
import { settled } from './exchangeChecks.mjs'
import { ev, received } from './eventFakes.mjs'

const question = 'Read my newest mail.'
const reply = 'No mailbox is connected.'
const notes = [{ key: 'chat.action', target: 'connections' }, { key: 'chat.action', target: 'usage' }]
const turn = (message, text, notes = []) => ({
  mark: CASES.words.mark,
  frames: [received(1, 'q1', message), ev(2, 'answer.committed', 'q1', { kind: 'answer', text, notes }),
    ev(3, 'request.state', 'q1', { state: 'answered' })],
})
const reference = turn(question, reply, notes)
const saved = {
  mark: CASES.words.mark,
  frames: [received(1, 'q1', 'Save the time and check the address.'),
    ev(2, 'receipt.recorded', 'q1', { receipt_id: 'r1', kind: 'record', summary: 'Saved for Tuesday.', told: { state: 'done', outcome: 'done' } }),
    ev(3, 'answer.committed', 'q1', { kind: 'answer', text: 'The address is correct.' })],
}

async function checkDivider(box) {
  assert.ok(await box.evaluate(el => {
    const line = el.querySelector('.k-exchange__divider')
    if (!line) return false
    const r = line.getBoundingClientRect()
    const css = getComputedStyle(line)
    return r.width >= el.clientWidth * 0.7 && r.height >= 1 && r.height <= 2 && css.visibility === 'visible'
      && Number(css.opacity) > 0 && r.top >= el.querySelector('h2').getBoundingClientRect().bottom - 1
      && r.bottom <= el.querySelector('.k-exchange__speaker').getBoundingClientRect().top + 1
  }), 'visible divider between speakers')
}

async function face(button) {
  return button.evaluate(el => {
    const { backgroundColor, color, borderRadius, borderColor, borderStyle, fontWeight } = getComputedStyle(el)
    return { backgroundColor, color, borderRadius, borderColor, borderStyle, fontWeight }
  })
}

/** The button stands whole inside its exchange. */
async function inside(button) {
  assert.ok(await button.evaluate(el => {
    const box = el.closest('[data-k-exchange]')
    if (!box || !el.hasAttribute('data-k-answer-action')) return false
    const b = box.getBoundingClientRect()
    const r = el.getBoundingClientRect()
    return r.width && r.height && r.top >= b.top && r.bottom <= b.bottom && r.left >= b.left && r.right <= b.right
  }), 'action inside the exchange')
}

async function checkAction(button, faces) {
  await inside(button)
  const primary = await button.getAttribute('data-primary') === 'true'
  assert.deepEqual(await face(button), faces[primary], 'shared action style')
}

test('chat box, speaker order, mirrored actions and keyboard path', async () => {
  const problems = []
  for await (const { page, show } of browserSession({ width: 1440, height: 900 }, problems)) {
    const box = page.locator('[data-k-exchange]')
    const orb = box.locator('.k-exchange__orb')
    const log = page.locator('[data-hud="transcript"]')
    const speaker = box.locator('.k-exchange__speaker')
    const copy = box.getByTestId('chat2-copy')
    const button = name => page.getByRole('button', { name, exact: true })
    const connect = button('Connections')
    const budget = button('Review monthly budget')
    for (const [width, height] of [[1440, 900], [390, 844], [1920, 320]]) {
      const size = { width, height, phone: width === 390 }
      await page.setViewportSize({ width, height })
      const draw = async c => {
        await show(c, size)
        assert.equal(await page.evaluate(settled), true)
        assert.equal(await box.count(), 1)
        assert.equal(await speaker.innerText(), 'KALMEX')
        assert.ok(await orb.isVisible())
        await orb.evaluate(image => image.decode())
        await checkDivider(box)
      }
      await draw(CASES.undelivered)
      await draw(reference)
      if (process.env.KALMEX_CHAT_BOX_SHOTS) {
        await page.screenshot({ path: join(process.env.KALMEX_CHAT_BOX_SHOTS, `exchange-${width}x${height}.png`), animations: 'disabled' })
      }
      const faces = { true: await face(connect), false: await face(budget) }
      assert.notEqual(faces.true.backgroundColor, faces.false.backgroundColor)
      assert.equal(faces.false.borderStyle, 'solid')
      await checkAction(connect, faces)
      await checkAction(budget, faces)
      assert.equal(await orb.evaluate(el => el.getAnimations().length), 0)
      const tree = await box.ariaSnapshot()
      const index = ['You', question, 'KALMEX', reply, 'Connections', 'Review monthly budget'].map(word => tree.indexOf(word))
      assert.ok(index.every((v, i) => v >= 0 && (!i || v > index[i - 1])), tree)
      if (height > 320) {
        const gap = await log.evaluate(el => el.getBoundingClientRect().bottom - el.querySelector('[data-k-exchange]').getBoundingClientRect().bottom)
        assert.ok(gap >= -1 && gap <= 32, 'bottom gap ' + gap)
      }
      for (const dir of ['ltr', 'rtl']) {
        await page.evaluate(dir => { document.documentElement.dir = dir }, dir)
        assert.equal(await page.evaluate(settled), true)
        // One read of one layout: four separate reads could each see a different one.
        const [o, c, s, a] = await box.evaluate((el, marks) => marks.map(mark => {
          const { x, y, height } = el.querySelector(mark).getBoundingClientRect()
          return { x, y, height }
        }), ['.k-exchange__orb', '[data-testid="chat2-copy"]', '.k-exchange__speaker', '[data-testid="chat2-answer-text"]'])
        assert.ok(dir === 'ltr' ? o.x < s.x && c.x > s.x : o.x > s.x && c.x < s.x,
          'speaker order ' + JSON.stringify({ dir, width, height, orb: o, copy: c, speaker: s }))
        assert.ok(c.y < a.y && Math.abs(c.y + c.height / 2 - s.y - s.height / 2) < 15)
        assert.equal(await box.locator('[data-hud="reply-foot"] button').count(), 2)
      }
      await page.evaluate(() => { document.documentElement.dir = 'ltr' })
      await connect.focus()
      await page.keyboard.press('Tab')
      assert.ok(await budget.evaluate(el => document.activeElement === el))

      if (width === 1440) {
        await box.locator('.k-exchange__divider').evaluate(el => el.remove())
        await assert.rejects(checkDivider(box), /visible divider/)
        await connect.evaluate(el => document.body.append(el))
        await assert.rejects(checkAction(connect, faces), /action inside/)
        await draw(reference)
        await connect.evaluate(el => { el.style.borderRadius = '50%' })
        await assert.rejects(checkAction(connect, faces), /shared action style/)
      }

      await draw(CASES.repairs)
      const services = box.getByTestId('chat2-connect')
      assert.equal(await services.count(), 2)
      for (const action of await services.all()) await checkAction(action, faces)

      await page.emulateMedia({ reducedMotion: 'no-preference' })
      await draw({ ...CASES.streaming, setup: { liveFrames: true } })
      assert.equal(await orb.getAttribute('data-writing'), 'true')
      assert.ok(await orb.evaluate(el => el.getAnimations().length > 0))
      assert.equal(await box.locator('[data-hud="reply-foot"]').count(), 0)
      await page.evaluate(frames => window.__pushChatFrames(frames), turn('Hello', 'Hello there, the oven is on.').frames.slice(1))
      await copy.waitFor()
      assert.equal(await orb.evaluate(el => el.getAnimations().length), 0)
      await page.emulateMedia({ reducedMotion: 'reduce' })
      await page.waitForFunction(() => document.documentElement.dataset.kMotion === 'reduce')   // the page hears of it on its next frame
      assert.equal(await orb.evaluate(el => el.getAnimations().length), 0)
      await draw(saved)
      for (const line of ['The address is correct.', 'Saved for Tuesday.']) assert.ok((await box.innerText()).includes(line))
      for (const message of ['', '🧁']) {
        await draw(turn(message, 'Ready.'))
        assert.equal(await box.getByTestId('chat2-message').textContent(), message)
      }
      await draw(turn(question.repeat(30), reply.repeat(60)))
      const expand = box.locator('h2 button')
      await expand.focus()
      await page.keyboard.press('Enter')
      assert.equal(await expand.getAttribute('aria-expanded'), 'true')
      await checkDivider(box)
      assert.ok(await log.evaluate(el => el.scrollHeight > el.clientHeight && el.scrollWidth <= el.clientWidth + 1))
      await draw(CASES.undelivered)
      await checkAction(button('Remove'), faces)
      await draw(CASES.checking)
      await button('Remove').waitFor()
      assert.ok(await box.getByTestId('chat-checking').isVisible())
      await button('Remove').click()
      await box.waitFor({ state: 'detached' })
    }
  }
  assert.deepEqual(problems, [])
})
