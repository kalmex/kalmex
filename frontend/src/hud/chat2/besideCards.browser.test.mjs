// The cards beside the chat and the sign of running work, measured on the drawn page: a card has the corners and the line of its message's box and reaches from its top to its bottom; a mail has
// the same small card whether it was written or waits to go out, and is read and sent only where it opens; running work is the line inside its own exchange, and no
// word of its stage is on the screen. KALMEX_CARD_SHOTS (a folder) takes a picture of every scene.
import assert from 'node:assert/strict'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { browserSession } from './exchangeBrowser.mjs'
import { SCENES, SHORT, chat, job, mail, task } from './cardScenes.mjs'
import { ev, received, words } from './eventFakes.mjs'
import { limit } from '../../testLimit.mjs'

const SHOTS = process.env.KALMEX_CARD_SHOTS || ''
const HOME = { fixturePath: '/home-layout-test.html', launchArgs: ['--disable-webgl'] }
const NEAR = 0.6                 // px: the same line of the screen
const APART = 8

const show = (page, frames, { phone = false, ...setup } = {}) => page.evaluate(args => window.__show(args),
  { frames, chat: true, phone, setup: { many: true, liveFrames: true, ...setup } })
const push = (page, ...frames) => page.evaluate(list => window.__pushChatFrames(list), frames)

/** Everything a card is measured by, once nothing on the page moves any more. */
async function places(page) {
  const read = () => page.evaluate(() => {
    const box = el => { const { left, top, right, bottom } = el.getBoundingClientRect(); return { left, top, right, bottom } }
    const look = el => { const own = getComputedStyle(el), rim = getComputedStyle(el, '::before')
      return [own.borderTopLeftRadius, own.borderEndEndRadius, own.boxShadow, own.backgroundImage, rim.padding,
        // an opened card has the same line in gold
        ...(el.dataset.lit ? [] : [rim.backgroundImage])].join(' | ') }
    const log = document.querySelector('[data-hud="transcript"]')
    return {
      cards: [...document.querySelectorAll('.cb-block .cb-card')].map(el => {
        const [top, buttons] = el.children
        const own = el.getBoundingClientRect()
        return { ...box(el), id: el.dataset.actionId, look: look(el), head: top.getBoundingClientRect().top - own.top,
          foot: own.bottom - buttons.getBoundingClientRect().bottom, buttons: [...buttons.querySelectorAll('button')].map(b => b.innerText.trim()),
          cut: [...el.querySelectorAll('*')].filter(e => getComputedStyle(e).visibility === 'visible' && e.getClientRects().length && !e.closest('svg')
            && !e.matches('[data-cb-more], [data-cb-more] *')).some(e => {
            const r = e.getBoundingClientRect()
            return r.left < own.left || r.right > own.right || r.top < own.top || r.bottom > own.bottom || e.scrollHeight > e.clientHeight + 2 && getComputedStyle(e).overflowY !== 'visible'
          }),
          lines: el.innerText.split('\n').map(line => line.trim()).filter(Boolean) }
      }),
      boxes: [...log.querySelectorAll('[data-k-exchange]')].map(el => ({ ...box(el), id: el.dataset.requestId, look: look(el) })),
      view: box(log), lamp: box(document.querySelector('[data-hud="lamp"]')), scrolls: !!document.querySelector('.cb-block[data-scrolls]'),
    }
  })
  let last = ''
  for (let n = 0; n < 60; n += 1) {
    const now = await read()
    if (JSON.stringify(now) === last) return now
    last = JSON.stringify(now)
    // whole frames, not only time: the first ones of a page can take a second each
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))))
    await page.waitForTimeout(60)
  }
  throw new Error('the page never came to rest: ' + last)
}

/** Where a card has to stand at a message: its top and bottom, as far as they are in view and under the Overview panel. */
const seen = (box, { view, lamp }) => ({ top: Math.max(box.top, Math.ceil(lamp.bottom) + 12), bottom: Math.min(box.bottom, view.bottom) })
const near = (a, b, at) => assert.ok(Math.abs(a - b) <= NEAR, `${at}: ${a} is not ${b}`)

/** What a screen reader is told of the cards: an item of a list keeps its own role, so the card in it is the group with the name. */
const listed = page => page.locator('.cb-cards').evaluate(list => [...list.children].map(item => {
  const card = item.firstElementChild
  return [item.tagName, item.getAttribute('role'), item.children.length, card.getAttribute('role'), !!card.getAttribute('aria-label')]
}))

function always(now, at) {
  now.cards.forEach((card, i) => {
    assert.ok(now.boxes[0].look.startsWith(card.look), `${at}: ${card.id} has the corners, the ground and the line of the message box`)
    near(card.head, 14, `${at}: the words of ${card.id} stand at its top`)
    near(card.foot, 14, `${at}: the buttons of ${card.id} stand at its bottom`)
    assert.equal(card.cut, false, `${at}: nothing of ${card.id} is cut`)
    assert.equal(new Set(card.lines).size, card.lines.length, `${at}: ${card.id} says nothing twice: ${card.lines}`)
    assert.ok(card.top >= now.lamp.bottom, `${at}: ${card.id} is not under the Overview panel`)
    if (i) assert.ok(card.top - now.cards[i - 1].bottom >= APART - 0.1, `${at}: ${card.id} keeps its distance`)
  })
}

test('a card has the corners of its message box and reaches from its top to its bottom; the others stand above it', { timeout: limit(180000) }, async ({ signal }) => {
  const errors = []
  if (SHOTS) mkdirSync(SHOTS, { recursive: true })
  for await (const { page } of browserSession({ width: 1366, height: 768 }, errors, { ...HOME, signal })) {
    for (const [width, height] of [[1366, 768], [1920, 1080]]) {
      await page.setViewportSize({ width, height })
      const shown = async name => {
        await show(page, SCENES[name])
        await page.locator('[data-k-exchange]').first().waitFor()
        await page.evaluate(() => document.fonts.ready)
        if (!name.startsWith('running')) await page.locator('.cb-card').first().waitFor()
        await page.waitForTimeout(400)                       // the chat slides in
        const now = await places(page)
        if (SHOTS) await page.screenshot({ path: join(SHOTS, `${name}-${width}x${height}.png`) })
        always(now, `${name} at ${width}`)
        return now
      }
      const at = (now, card, box, name) => {
        const want = seen(box, now)
        near(card.top, want.top, `${name} at ${width}: the top of ${card.id}`)
        near(card.bottom, want.bottom, `${name} at ${width}: the bottom of ${card.id}`)
      }
      let now = await shown('one-card')
      at(now, now.cards[0], now.boxes[1], 'one card')

      now = await shown('three-cards-three-answers')
      at(now, now.cards[2], now.boxes[2], 'three answers')
      near(now.cards[1].bottom, now.boxes[1].bottom, 'the second card ends with its message')
      if (width === 1920) now.cards.forEach((card, i) => at(now, card, now.boxes[i], 'three answers'))

      now = await shown('three-cards-one-answer')
      at(now, now.cards[2], now.boxes[1], 'one answer, the newest')
      if (width === 1920) at(now, now.cards[1], now.boxes[0], 'one answer, the one before it')
      near(now.cards[1].bottom, now.boxes[0].bottom, 'the one before it ends with the message above')
      near(now.cards[0].bottom, now.cards[1].top - APART, 'the first stands right above them, for there is no message there')
      // opened, a card grows and keeps its place, and says nothing twice
      await page.locator('[data-action-id="a3"] [data-cb-more]').click()
      now = await places(page)
      always(now, 'an opened card at ' + width)
      near(now.cards[2].bottom, now.boxes[1].bottom, 'the opened card ends with its message')

      now = await shown('short-mail')
      const small = now.cards[0].lines
      at(now, now.cards[0], now.boxes[1], 'a mail')
      assert.deepEqual(now.cards[0].buttons, ['Edit', 'Not now'])
      now = await shown('long-mail')
      at(now, now.cards[0], now.boxes[1], 'a long mail')
      assert.deepEqual([now.cards[0].buttons, now.cards[0].lines], [['Edit', 'Not now'], small], 'a long mail has the same card as a short one')
      now = await shown('cards-and-running')
      assert.deepEqual(await listed(page), now.cards.map(() => ['LI', null, 1, 'group', true]), 'a list whose every item holds one named card')
      near(now.cards[1].bottom, now.boxes[2].bottom, 'cards beside running work')
      for (const name of ['running-1-step', 'running-3-steps', 'running-9-steps', 'running-behind']) {
        await shown(name)
        assert.equal(await page.locator('.cb-block').count(), 0, 'no block of running work beside the chat')
      }
    }
    // the phone: the same cards in the sheet
    await page.setViewportSize({ width: 390, height: 844 })
    for (const [name, buttons] of Object.entries({ 'one-card': ['Approve', 'Reject'], 'three-cards-three-answers': null, 'three-cards-one-answer': null,
      'short-mail': ['Edit', 'Not now'], 'long-mail': ['Edit', 'Not now'], 'running-1-step': null, 'running-3-steps': null, 'running-9-steps': null,
      'running-behind': null, 'cards-and-running': ['Approve', 'Reject', 'Edit', 'Not now'] })) {
      await show(page, SCENES[name], { phone: true })
      await page.locator('[data-k-exchange]').first().waitFor()
      await page.waitForTimeout(500)
      const bar = page.locator('[data-cb-bar]')
      assert.equal(await bar.count(), name.startsWith('running') ? 0 : 1, name)
      if (SHOTS) await page.screenshot({ path: join(SHOTS, `${name}-390x844.png`) })
      if (name.startsWith('running')) continue
      if (name === 'cards-and-running') assert.match(await bar.innerText(), /1 job/)
      await bar.click()
      await page.locator('.cb-sheet').waitFor()
      await page.waitForTimeout(300)
      if (SHOTS) await page.screenshot({ path: join(SHOTS, `${name}-390x844-open.png`) })
      if (buttons) assert.deepEqual(await page.locator('.cb-card__do button').allInnerTexts(), buttons, name)
      for (const box of await page.locator('.cb-card__do button').evaluateAll(els => els.map(el => el.getBoundingClientRect().height))) assert.ok(box >= 44, name + ': room for a finger')
      await page.keyboard.press('Escape')
    }
  }
  assert.deepEqual(errors, [])
})

test('the cards keep to their messages while the person reads and while an answer grows', { timeout: limit(120000) }, async ({ signal }) => {
  const errors = []
  for await (const { page } of browserSession({ width: 1366, height: 768 }, errors, { ...HOME, signal })) {
    const long = 'A line of the answer.\n\n'.repeat(9)
    await show(page, chat(['q0', 'First question.', [], long], ['q1', 'Order paper bags.', [task('a1', 'Order paper bags', 'Monday')], long], ['q2', 'Order flour.', [task('a2', 'Order flour', 'Monday')], long]))
    await page.locator('.cb-card').nth(1).waitFor()
    await places(page)
    const log = page.locator('[data-hud="transcript"]')
    for (const by of [-80, -120, -200, -300, -90, 160, 400]) {
      await log.evaluate((el, y) => { el.dispatchEvent(new WheelEvent('wheel')); el.scrollTop += y }, by)
      const now = await places(page)
      always(now, 'read ' + by)
      const [first, second] = now.cards
      const own = seen(now.boxes[1], now)
      // while its message has room for it in view, the first card stands exactly there; else as near as the column allows
      if (own.bottom - own.top >= 130 && second.top >= own.bottom) { near(first.top, own.top, 'the top, read ' + by); near(first.bottom, own.bottom, 'the bottom, read ' + by) }
      assert.ok(second.bottom <= 768 - 24, 'inside the window')
    }
    // an answer that grows takes the chat to its end; what is drawn never shows a card beside its message
    await show(page, [...chat(['q0', 'First question.', [], long], ['q1', 'Order paper bags.', [task('a1', 'Order paper bags', 'Monday')], 'Ready to confirm.']), received(60, 'q2', 'Now tell me a long story.')])
    await page.locator('.cb-card').waitFor()
    await places(page)
    await page.evaluate(() => {
      window.__apart = []
      // what a frame really draws is known only behind the last notice of a new size in it: two of them, one deeper than the other
      const last = (el, then) => { const watch = new ResizeObserver(() => { watch.disconnect(); then() }); watch.observe(el) }
      const words = document.querySelector('[data-request-id="q1"] .k-exchange__q-text')
      const frame = () => {
        last(words, () => last(words.firstElementChild, () => {
          const box = document.querySelector('[data-k-exchange][data-request-id="q1"]').getBoundingClientRect()
          const card = document.querySelector('.cb-card').getBoundingClientRect()
          const now = [box.top, card.top - box.top, card.bottom - box.bottom].map(Math.round)
          if (box.top > 70 && String(window.__apart.at(-1)) !== String(now)) window.__apart.push(now)
        }))
        requestAnimationFrame(frame)
      }
      frame()
    })
    let at = 0
    const frames = () => page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(done)))))
    for (let n = 0; n < 12; n += 1) {
      const text = 'The baker opened before dawn, and the street smelled of bread. '.repeat(2) + '\n\n'
      await push(page, words('q2', at, text))
      at += text.length
      await page.waitForTimeout(60)
      await frames()
    }
    const apart = await page.evaluate(() => window.__apart)
    assert.ok(new Set(apart.map(([top]) => top)).size > 3, 'the chat moved: ' + JSON.stringify(apart))
    assert.ok(apart.every(([, top, bottom]) => !top && !bottom), 'every drawn frame: ' + JSON.stringify(apart))
  }
  assert.deepEqual(errors, [])
})

test('a mail has one small card, Edit opens it in the chat, and only there it is sent', { timeout: limit(120000) }, async ({ signal }) => {
  const errors = []
  for await (const { page } of browserSession({ width: 1366, height: 768 }, errors, { ...HOME, signal })) {
    const posts = () => page.evaluate(() => (window.__posts || []).map(p => [p.path.split('/').slice(4).join('/'), p.body]))
    const card = id => page.locator(`.cb-card[data-action-id="${id}"]`), button = (id, name) => card(id).getByRole('button', { name, exact: true })
    const lines = async id => (await card(id).innerText()).split('\n').map(l => l.trim()).filter(Boolean)
    await show(page, SCENES['short-mail'])
    await button('m1', 'Edit').waitFor()
    assert.deepEqual(await lines('m1'), ['DraftFlowers for Friday', 'dana.levi@flower-market.example', 'Edit', 'Not now'], 'no word of the mail, no sending')
    await button('m1', 'Edit').click()
    const mailWindow = page.getByTestId('chat2-mail')
    await mailWindow.waitFor()
    assert.deepEqual(await lines('m1'), ['DraftFlowers for Friday', 'Open in the chat'], 'its card stays while it is open')
    const said = (await mailWindow.innerText()).split('\n').filter(Boolean)
    assert.equal(new Set(said).size, said.length, String(said))
    await page.keyboard.press('Escape')
    await button('m1', 'Edit').click()
    await page.getByTestId('chat2-draft-send').click()
    await page.locator('[data-action-id="m1"][data-state="done"]').waitFor()
    assert.deepEqual(await posts(), [['m1/decide', { decision: 'approve', seen: 'sm1' }]])

    // a written draft has the very same card; put away it leaves a link, and what is open in the chat has its card again
    const note = n => ({ key: 'mail.draft', draft_id: 'd' + n, from: 'info@corner-bakery.example', to: 'noa@example.org', subject: 'Offer ' + n, text: 'Hello Noa.', files: [] })
    const many = [1, 2, 3, 4, 5].flatMap(n => [received(n * 10, 'q' + n, 'Write offer ' + n), ev(n * 10 + 1, 'answer.committed', 'q' + n, { kind: 'answer', text: 'The draft is ready.', notes: [note(n)] }), ev(n * 10 + 2, 'request.state', 'q' + n, { state: 'answered' })])
    await show(page, many)
    await card('d5').waitFor()
    assert.equal(await page.getByTestId('chat2-mail-card').count(), 5, 'every draft, not only the newest')
    assert.deepEqual(await lines('d5'), ['DraftOffer 5', 'noa@example.org', 'Edit', 'Not now'])
    await button('d5', 'Not now').click()
    await card('d5').waitFor({ state: 'detached' })
    await page.locator('[data-request-id="q5"]').getByRole('button', { name: /Mail to noa@example\.org/ }).click()
    await mailWindow.waitFor()
    await card('d5').getByText('Open in the chat').waitFor()
    await page.keyboard.press('Escape')
    await button('d5', 'Edit').waitFor()

    // several of one message can be put away at once, as before
    await page.evaluate(() => { window.__posts = [] })
    await show(page, chat(['q1', 'Write to both.', [mail('m1', SHORT), mail('m2', SHORT, { to: 'noa@paper-bags.example', subject: 'Bags', outside: [], tool: 'save_draft' })], 'Both mails are ready.']))
    await button('m2', 'Edit').waitFor()
    always(await places(page), 'two mails')
    await page.getByRole('button', { name: 'Reject all (2)' }).click()
    await page.locator('[data-action-id="m2"][data-state="rejected"]').waitFor()
    assert.deepEqual((await posts()).map(([path]) => path), ['m1/decide', 'm2/decide'])

    // words of somebody else than the recipient are named where the mail is read
    await show(page, chat(['q1', 'Forward it.', [mail('m1', SHORT, { to: 'noa@paper-bags.example', outside: ['Dana Levi <dana@flower-market.example>'] })], 'Ready.']))
    await button('m1', 'Edit').click()
    await mailWindow.getByText('Uses text from Dana Levi <dana@flower-market.example>').waitFor()
  }
  assert.deepEqual(errors, [])
})

test('running work is the line in its own exchange: real steps, a Stop, no words, and the plain line at its end', { timeout: limit(120000) }, async ({ signal }) => {
  const errors = []
  for await (const { page } of browserSession({ width: 1366, height: 768 }, errors, { ...HOME, signal })) {
    const row = page.locator('[data-k-exchange][data-request-id="q1"]')
    const line = row.locator('.k-exchange__line')
    const pieces = () => line.locator('i').evaluateAll(els => els.map(el => el.dataset.state))
    const heard = () => line.getByRole('status').innerText()
    const height = () => row.evaluate(el => el.getBoundingClientRect().height)
    // what the eye finds in the exchange: every text that is drawn, without what only a screen reader gets
    const drawn = () => row.evaluate(el => [...el.querySelectorAll('*')].filter(e => !e.closest('.k-sr-only') && e.childElementCount === 0 && e.getClientRects().length).map(e => e.textContent).join(' '))
    const flows = { j1: { ms: 900, job: { state: 'running', title: 'Compare flour prices of three suppliers' }, steps: [{ n: 1, kind: 'goal', state: 'done', round: 1, at: 0, ms: 900 }] } }
    for (const count of [1, 3, 9]) {
      await show(page, SCENES[count === 1 ? 'running-1-step' : `running-${count}-steps`], { flows })
      await line.waitFor()
      assert.deepEqual(await pieces(), [...Array(count - 1).fill('done'), 'running'])
      assert.match(await heard(), new RegExp(`^Compare flour prices of three suppliers: Step ${count}: `))
      assert.doesNotMatch(await drawn(), /Step|Thinking|Stop|Show the steps/)
      const [person, bar, kalmex] = await Promise.all(['.k-exchange__q-text', '.k-exchange__steps', '.k-exchange__reply'].map(q => row.locator(q).boundingBox()))
      assert.ok(person.y + person.height <= bar.y + bar.height / 2 && bar.y + bar.height / 2 <= kalmex.y, 'between the person and Kalmex')
    }
    // a step comes: one piece more; the end: the plain line, and nothing around it moved
    const running = await height()
    await push(page, { type: 'step', request_id: 'j1', step: { n: 9, kind: 'think', state: 'done', round: 5, at: 1, ms: 5 } },
      { type: 'step', request_id: 'j1', step: { n: 10, kind: 'answer', state: 'running', round: 5, at: 2 } })
    await page.waitForFunction(() => document.querySelectorAll('.k-exchange__steps i').length === 10)
    // a press on the bar opens the steps, by mouse and by keyboard
    await line.getByRole('button', { name: 'Show the steps' }).click()
    await page.getByTestId('flow-window').waitFor()
    await page.keyboard.press('Escape')
    await page.getByTestId('flow-window').waitFor({ state: 'detached' })
    await page.locator('.k-exchange__steps:focus').press('Tab')
    assert.equal(await page.evaluate(() => document.activeElement.getAttribute('aria-label')), 'Stop')
    assert.equal(await line.getByRole('button', { name: 'Stop' }).getAttribute('title'), 'Stop')
    await page.keyboard.press('Enter')
    await line.locator('button:disabled').waitFor()
    assert.deepEqual(await page.evaluate(() => window.__posts.map(p => [p.path, p.body])), [['/brain/v2/actions/j1/job', { do: 'stop' }]])
    await push(page, ev(90, 'action.changed', 'q1', job('j1', 'Compare flour prices of three suppliers', 'stopped')))
    await line.waitFor({ state: 'detached' })
    assert.equal(await row.locator('hr').count(), 1)
    assert.ok(Math.abs(await row.locator('.k-exchange__reply').evaluate(el => el.getBoundingClientRect().top - el.closest('article').getBoundingClientRect().top)
      - await row.locator('hr').evaluate(el => el.getBoundingClientRect().top - el.closest('article').getBoundingClientRect().top)) < 12)
    assert.equal(await page.evaluate(() => document.activeElement.dataset.requestId), 'q1', 'the keyboard stays at the exchange')

    // a Stop that does not get through says so, and can be pressed again
    await show(page, SCENES['running-3-steps'], { jobRefused: true })
    await line.getByRole('button', { name: 'Stop' }).click()
    await row.getByRole('alert').getByText('Could not stop this work. Try again.').waitFor()
    assert.ok(await line.getByRole('button', { name: 'Stop' }).isEnabled())

    // the job waits for a yes: nothing runs; an answer the person wrote on from has the same line, and its end takes no room
    await show(page, [...SCENES['running-3-steps'], ev(90, 'action.changed', 'q1', job('j1', 'Compare flour prices of three suppliers', 'waiting'))])
    await line.locator('i[data-state="waiting"]').waitFor()
    assert.match(await heard(), /Waits for your yes/)
    await show(page, SCENES['running-behind'])
    await line.waitFor()
    assert.deepEqual(await pieces(), ['done', 'done', 'running'])
    assert.doesNotMatch(await drawn(), /On it|Waiting|Step|Search/)
    const before = await height()
    await push(page, words('q1', 0, 'The mill is'))
    await row.getByText('The mill is').waitFor()
    assert.ok(await height() > before && await line.count() === 1, 'the words come under the line')

    // the light runs only for who wants motion, and turns with the direction of the page
    const motion = () => line.locator('i[data-state="running"]').evaluate(el => { const s = getComputedStyle(el, '::before'); return [s.animationName, s.animationDirection] })
    assert.equal((await motion())[0], 'none')
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    await page.waitForFunction(() => document.documentElement.dataset.kMotion !== 'reduce')   // the page hears of it on its next frame
    assert.deepEqual(await motion(), ['k-step-runs', 'normal'])
    await page.evaluate(() => { document.documentElement.dir = 'rtl' })
    assert.deepEqual(await motion(), ['k-step-runs', 'reverse'])
    await page.evaluate(() => { document.documentElement.dir = 'ltr' })
    assert.ok(running > 0)
  }
  assert.deepEqual(errors, [])
})
