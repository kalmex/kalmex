import test from 'node:test'
import assert from 'node:assert/strict'
import { join } from 'node:path'
import { browserSession } from './exchangeBrowser.mjs'
import { CASES } from './exchangeCaseFakes.mjs'
import { settled } from './exchangeChecks.mjs'
import { ev, received } from './eventFakes.mjs'

const question = 'Keep answers to five sentences.'
const reply = 'Change your reply limit from 2 sentences to 5?'
const notes = [{ open_confirmations: [{ id: 'q1', seq: 1, kind: 'style_confirm' }] },
  { key: 'fact.limit', unit: 'max_sentences', previous: 2, proposed: 5 }]
const turn = (message, text, notes = []) => ({
  mark: CASES.words.mark,
  frames: [received(1, 'q1', message), ev(2, 'answer.committed', 'q1', { kind: 'answer', text, notes }),
    ev(3, 'request.state', 'q1', { state: 'answered' })],
})
const reference = { ...turn(question, reply, notes), setup: { replyOnSend: 'Recorded.' } }
const three = {
  mark: CASES.words.mark,
  frames: [received(1, 'q1', 'Save the time and check the address.'),
    ev(2, 'ack.committed', 'q1', { text: 'Checking the address.' }),
    ev(3, 'receipt.recorded', 'q1', { receipt_id: 'r1', kind: 'record', summary: 'Saved for Tuesday.', told: { state: 'done', outcome: 'done' } }),
    ev(4, 'answer.committed', 'q1', { kind: 'result', text: 'The address is correct.' })],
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

/** The button stands whole inside its exchange. The quiet way out has the look of a text, so it is no action of the shared style. */
async function inside(button, quiet = false) {
  assert.ok(await button.evaluate((el, quiet) => {
    const box = el.closest('[data-k-exchange]')
    if (!box || !quiet && !el.hasAttribute('data-k-answer-action')) return false
    const b = box.getBoundingClientRect()
    const r = el.getBoundingClientRect()
    return r.width && r.height && r.top >= b.top && r.bottom <= b.bottom && r.left >= b.left && r.right <= b.right
  }, quiet), 'action inside the exchange')
}

async function checkAction(button, faces) {
  await inside(button)
  const primary = await button.getAttribute('data-primary') === 'true'
  assert.deepEqual(await face(button), faces[primary], 'shared action style')
}

test('chat box, speaker order, mirrored actions, confirmation and keyboard path', async () => {
  const problems = []
  for await (const { page, show } of browserSession({ width: 1440, height: 900 }, problems)) {
    const box = page.locator('[data-k-exchange]')
    const orb = box.locator('.k-exchange__orb')
    const log = page.locator('[data-hud="transcript"]')
    const speaker = box.locator('.k-exchange__speaker')
    const copy = box.getByTestId('chat2-copy')
    const button = name => page.getByRole('button', { name, exact: true })
    const use = button('Use 5 sentences')
    const keep = button('Keep 2')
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
      const second = await face(button('Remove'))          // the look of every action that is not the main one
      await draw(reference)
      if (process.env.KALMEX_CHAT_BOX_SHOTS) {
        await page.screenshot({ path: join(process.env.KALMEX_CHAT_BOX_SHOTS, `exchange-${width}x${height}.png`), animations: 'disabled' })
      }
      const faces = { true: await face(use), false: second }
      assert.notEqual(faces.true.backgroundColor, faces.false.backgroundColor)
      assert.equal(faces.false.borderStyle, 'solid')
      await checkAction(use, faces)
      await inside(keep, true)
      assert.notDeepEqual(await face(keep), faces.true, 'the quiet way out does not look like the decision')
      assert.equal(await orb.evaluate(el => el.getAnimations().length), 0)
      const tree = await box.ariaSnapshot()
      const index = ['You', question, 'KALMEX', reply, 'Keep 2', 'Use 5 sentences'].map(word => tree.indexOf(word))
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
      await keep.focus()
      await page.keyboard.press('Tab')
      assert.ok(await use.evaluate(el => document.activeElement === el))

      if (width === 1440) {
        await box.locator('.k-exchange__divider').evaluate(el => el.remove())
        await assert.rejects(checkDivider(box), /visible divider/)
        await use.evaluate(el => document.body.append(el))
        await assert.rejects(checkAction(use, faces), /action inside/)
        await draw(CASES.approval)
        const approve = box.getByRole('button', { name: /^Approve$/ })
        await checkAction(approve, faces)
        await approve.evaluate(el => { el.style.borderRadius = '50%' })
        await assert.rejects(checkAction(approve, faces), /shared action style/)
      }

      for (const [control, accept] of [[use, true], [keep, false]]) {
        await draw(reference)
        await page.evaluate(() => {
          window.presses = []
          Object.defineProperty(window, '__confirmation', { configurable: true, set: v => window.presses.push(v) })
        })
        await control.evaluate(el => { el.click(); el.click() })
        await page.getByText('Recorded.', { exact: true }).first().waitFor()
        assert.deepEqual(await page.evaluate(() => window.presses), [{ question: 'q1', kind: 'style_confirm', accept }])
      }

      await draw(CASES.repairs)
      const connect = box.getByTestId('chat2-connect')
      assert.equal(await connect.count(), 2)
      for (const action of await connect.all()) await checkAction(action, faces)
      await draw(turn('Please repeat it.', 'Which part should I change?', [{ repeat: 'same' }]))
      await checkAction(button('Write it again'), faces)

      await page.emulateMedia({ reducedMotion: 'no-preference' })
      for (const c of [CASES.streaming, CASES.streamingWork]) {
        await draw({ ...c, setup: { liveFrames: true } })
        assert.equal(await orb.getAttribute('data-writing'), 'true')
        assert.ok(await orb.evaluate(el => el.getAnimations().length > 0))
        assert.equal(await box.locator('[data-hud="reply-foot"]').count(), 0)
        if (c === CASES.streaming) {
          await page.evaluate(frames => window.__pushChatFrames(frames), turn('Hello', 'Hello there, the oven is on.').frames.slice(1))
          await copy.waitFor()
          assert.equal(await orb.evaluate(el => el.getAnimations().length), 0)
        }
      }
      await page.emulateMedia({ reducedMotion: 'reduce' })
      await page.waitForFunction(() => document.documentElement.dataset.kMotion === 'reduce')   // the page hears of it on its next frame
      assert.equal(await orb.evaluate(el => el.getAnimations().length), 0)
      await draw(three)
      for (const line of ['Checking the address.', 'The address is correct.', 'Saved for Tuesday.']) assert.ok((await box.innerText()).includes(line))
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
