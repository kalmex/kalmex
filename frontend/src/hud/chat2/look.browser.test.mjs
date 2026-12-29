import assert from 'node:assert/strict'
import test from 'node:test'
import { browserSession } from './exchangeBrowser.mjs'
import { CASES } from './exchangeCaseFakes.mjs'
import { ev, received, routing } from './eventFakes.mjs'
import { limit } from '../../testLimit.mjs'

const label = 'M'.repeat(40)
const models = Array.from({ length: 14 }, (_, i) => ({ id: String(i), label, provider: 'test' }))
const view = { models, providers: [], kinds: [{ kind: 'conversation', honoured: true, quick: true,
  levels: ['chat'], resolved: { model: '0' }, quick_models: models.map(m => m.id) }] }

test('one press starts an empty chat and the chat controls leave the answer and input clear', { timeout: limit(120000) }, async ({ signal }) => {
  const errors = []
  for await (const { page } of browserSession({ width: 1366, height: 768 }, errors, {
    fixturePath: '/home-layout-test.html', signal, launchArgs: ['--disable-webgl'],
  })) {
    const id = name => page.getByTestId(name)
    const show = (chat, phone) => page.evaluate(args => window.__show(args),
      { frames: CASES.words.frames, setup: { fresh: true, view }, chat, phone })
    await show(false, false)
    await id('tile-deck').waitFor()
    assert.equal(await page.locator('[data-testid="tile-chat"], [data-testid="open-deck-btn"]').count(), 0)
    await id('chat-menu-btn').click()
    await page.waitForSelector('[data-chat-id="fresh"]')
    await page.waitForSelector('[data-testid="chat2-input"]:focus')
    assert.equal(await id('chat2-input').inputValue(), '')
    assert.equal(await id('chat2-request').count(), 0)
    for (const [width, height] of [[1366, 768], [768, 768], [390, 844], [320, 460]]) {
      const phone = width < 640
      await page.setViewportSize({ width, height })
      await show(true, phone)
      await id('chat-meter').waitFor()
      await id('chat-model').getByText(label).waitFor()
      await id('chat2-input').fill('Keep this in the original chat')
      const composer = page.locator('[data-hud="composer"]')
      const edge = await composer.boundingBox()
      const answer = await page.locator('[data-k-exchange]').first().boundingBox()
      assert.ok(Math.abs(answer.x - edge.x) < 1 && Math.abs(answer.width - edge.width) < 1, JSON.stringify({ width, edge, answer }))
      for (const name of ['chat-meter', 'chat-model', 'chat2-why', 'chat2-share', ...(phone ? [] : ['orb-mode-toggle', 'chat-menu-btn'])]) {
        await id(name).click()
        const pop = page.locator('[data-k-pop]')
        await pop.waitFor()
        if (name === 'chat-model') {
          await id('chat-model-all').scrollIntoViewIfNeeded()
          assert.ok(await id('chat-model-all').evaluate(el => {
            const r = el.getBoundingClientRect()
            return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2))
          }), 'last menu item reachable')
        }
        if (width === 1366 && name === 'chat-meter') {
          await page.setViewportSize({ width: 1300, height })
          await page.setViewportSize({ width, height })
        }
        await page.waitForTimeout(400)   // the transcript gives way to the open list with a short movement
        const menu = await pop.boundingBox()
        assert.ok(menu.x >= 0 && menu.x + menu.width <= width && menu.y >= 0 && menu.y + menu.height <= height, JSON.stringify(menu))
        for (const target of [composer, page.locator('[data-hud="transcript"]')]) {
          const box = await target.boundingBox()
          assert.ok(menu.x >= box.x + box.width + 6 || menu.x + menu.width + 6 <= box.x ||
            menu.y + menu.height + 6 <= box.y || menu.y >= box.y + box.height + 6, JSON.stringify({ name, width, menu, box }))
        }
        await page.keyboard.press('Escape')
        await pop.waitFor({ state: 'detached' })
      }
      if (phone) await id('phone-new-chat').click()
      else {
        await page.waitForTimeout(500)   // a button ignores a second press that comes at once (a double click)
        await id('chat-menu-btn').click()
        await id('new-chat-btn').click()
      }
      await page.waitForSelector('[data-chat-id="fresh"]')
      await page.waitForSelector('[data-testid="chat2-input"]:focus')
      assert.equal(await id('chat2-input').inputValue(), '')
    }
  }
  assert.deepEqual(errors, [])
})

test('an open list keeps the row the person scrolled to while the chat moves or the window changes', { timeout: limit(60000) }, async ({ signal }) => {
  const errors = []
  for await (const { page } of browserSession({ width: 768, height: 500 }, errors, {
    fixturePath: '/home-layout-test.html', signal, launchArgs: ['--disable-webgl'],
  })) {
    await page.evaluate(args => window.__show(args), { frames: CASES.words.frames, setup: { fresh: true, view }, chat: true, phone: false })
    await page.getByTestId('chat-model').getByText(label).waitFor()
    await page.getByTestId('chat-model').click()
    const list = page.locator('[data-k-pop] > .k-in')
    await list.waitFor()
    await page.waitForTimeout(400)   // the transcript gives way to the open list with a short movement
    const at = await list.evaluate(el => { el.scrollTop = 300; return el.scrollTop })
    assert.equal(at, 300)
    const moved = [() => document.querySelector('[data-hud="transcript"]').dispatchEvent(new Event('scroll')),
      () => window.dispatchEvent(new Event('resize'))]
    for (const move of moved) {
      await page.evaluate(move)
      await page.waitForTimeout(200)
      assert.equal(await list.evaluate(el => el.scrollTop), at)
    }
    await page.setViewportSize({ width: 768, height: 480 })
    await page.waitForTimeout(400)
    assert.equal(await list.evaluate(el => el.scrollTop), at)
  }
  assert.deepEqual(errors, [])
})

test('the waiting cards stand before the chat at their message, the steps stay open, and no small window covers either', { timeout: limit(120000) }, async ({ signal }) => {
  const errors = []
  const task = (id, title, more = {}) => ({ action_id: id, tool: 'create_task', title: 'Task', seen: 's', outside: [], always: false, state: 'waiting', result: null,
    undo: false, undone: false, by_itself: false, fields: [{ key: 'title', label: 'Title', value: title, choices: null }], ...more })
  const whole = 'https://collect.example/x?iban=DE89370400440532013000&more=' + '0123456789'.repeat(9)
  const link = task('l1', '', { tool: 'open_link', title: 'Read this page', outside: ['Dana <dana@' + 'long-'.repeat(12) + 'name.example>'],
    fields: [{ key: 'address', label: 'Address', value: whole, choices: null }] })
  // each turn: its message, its cards, a long answer
  const frames = (...turns) => turns.flatMap(([id, cards, lines], i) => [received(20 * i + 1, id, 'Prepare it.'),
    ...cards.map((card, n) => ev(20 * i + 2 + n, 'action.opened', id, card)), ev(20 * i + 17, 'request.outcome', id, { outcome: 'answer', routing: routing() }),
    ev(20 * i + 18, 'answer.committed', id, { kind: 'answer', text: 'Ready to confirm.\n\n'.repeat(lines) }), ev(20 * i + 19, 'request.state', id, { state: 'answered' })])
  const flows = Object.fromEntries(['q1', 'q2'].map(id => [id, { ms: 900, steps: [{ n: 1, kind: 'think', state: 'done', round: 1, at: 0, ms: 900 }] }]))
  for await (const { page, readStyles } of browserSession({ width: 1366, height: 768 }, errors, {
    fixturePath: '/home-layout-test.html', signal, launchArgs: ['--disable-webgl'],
  })) {
    await page.evaluate(() => localStorage.setItem('kalmex.hud.flow.p1', '1'))
    const id = name => page.getByTestId(name)
    const show = async (list, elsewhere) => {
      await page.evaluate(args => window.__show(args), { frames: list, chat: true, setup: { many: true, liveFrames: true, elsewhere, flows } })
      await page.locator('.cb-card').first().waitFor()
      await page.locator('.hud-flow-place [data-testid="flow"]').waitFor()
      if (elsewhere) await page.locator('[data-hud="action-lines"]').waitFor()
    }
    const places = () => page.evaluate(() => {
      const box = el => { const { left, top, right, bottom } = el.getBoundingClientRect(); return { left, top, right, bottom } }
      const of = q => [...document.querySelectorAll(q)].map(box)
      return { cards: of('.cb-card'), chat: of('[data-k-exchange], [data-hud="composer"]'), messages: of('[data-k-exchange]'), parts: of('.cb-content > *'),
        lamp: of('[data-hud="lamp"]')[0], log: of('[data-hud="transcript"]')[0], small: of('[data-k-pop]')[0] }
    })
    const apart = (a, b) => a.right <= b.left + 1 || b.right <= a.left + 1 || a.bottom <= b.top + 1 || b.bottom <= a.top + 1
    const inColumn = async at => {
      const { chat, parts, lamp } = await places()
      for (const part of parts) assert.ok(part.left >= 0 && chat.every(c => part.right <= c.left + 1) && part.top >= lamp.bottom - 1 && part.bottom <= innerHeight, at + JSON.stringify({ part, lamp }))
      assert.deepEqual((await readStyles('findings')).filter(line => /cb-|over the chat/.test(line)), [], at)
    }
    let innerHeight
    for (const [width, height] of [[1890, 900], [1366, 768], [1024, 768]]) {
      innerHeight = height
      const at = `${width}x${height} `
      await page.setViewportSize({ width, height })
      // two messages with cards: the newest card ends with its message, the one before it ends over it, the first at the
      // message above, also while the person scrolls (their measures: besideCards.browser.test.mjs)
      await show(frames(['q1', [task('a1', 'Order paper')], 3], ['q2', [task('a2', 'Call the printer'), task('a3', 'Print the list')], 3]), 22)
      const meets = async () => {
        let now
        for (let n = 0; n < 40; n += 1) {                              // the page may still take its fonts
          now = await places()
          const { cards, messages, log } = now
          const ends = Math.min(messages[1].bottom, log.bottom)
          const over = cards.slice(1).every((card, i) => card.top >= cards[i].bottom + 7.9)
          if (over && Math.abs(cards[2].bottom - ends) < 1) return inColumn(at)
          await page.waitForTimeout(50)
        }
        assert.fail(at + JSON.stringify(now))
      }
      await meets()
      const log = page.locator('[data-hud="transcript"]')
      await log.evaluate(el => { el.dispatchEvent(new WheelEvent('wheel')); el.scrollTop -= 60 })
      await meets()
      await page.locator('.cb-foot').getByRole('button', { name: '22 more in other chats' }).waitFor()
      // the small windows of an answer cover neither the cards nor the answer
      for (const name of ['chat2-why', 'chat2-share']) {
        await id(name).last().click()
        await page.locator('[data-k-pop][data-side]').waitFor()
        const { small, chat, parts } = await places()
        for (const other of [...chat, ...parts]) assert.ok(apart(small, other), at + name + JSON.stringify({ small, other }))
        await page.keyboard.press('Escape')
        await page.locator('[data-k-pop]').waitFor({ state: 'detached' })
      }
      // more cards than the column holds: it scrolls, and Approve all stays
      await show(frames(['q1', Array.from({ length: 9 }, (_, i) => task('t' + i, 'Task ' + i)), 1]), 22)
      await page.locator('.cb-block[data-scrolls]').waitFor()
      await inColumn(at)
      await page.locator('.cb-foot').getByRole('button', { name: 'Approve all' }).waitFor()
      // words from somebody else: all of them seen without a press, inside the card
      await show(frames(['q1', [link], 1]), 0)
      await page.getByText(whole).waitFor()
      await page.waitForTimeout(100)
      await inColumn(at)
      const card = page.locator('.cb-card')
      assert.match(await card.innerText(), /From Dana <dana@long-/)
      assert.ok(await card.evaluate(el => [el, ...el.querySelectorAll('*')].every(e => {
        const r = e.getBoundingClientRect(), c = el.getBoundingClientRect()
        return !r.width || (r.left >= c.left - 1 && r.right <= c.right + 1)
      })), at + 'the address stays inside its card')
    }
  }
  assert.deepEqual(errors, [])
})

test('steps that can not be read say so with one press of its own size, and the press reads them again', { timeout: limit(60000) }, async ({ signal }) => {
  const errors = []
  for await (const { page } of browserSession({ width: 1366, height: 768 }, errors, {
    fixturePath: '/home-layout-test.html', signal, launchArgs: ['--disable-webgl'],
  })) {
    await page.evaluate(() => localStorage.setItem('kalmex.hud.flow.p1', '1'))
    await page.evaluate(args => window.__show(args), { frames: CASES.words.frames, chat: true, setup: { flows: 'broken', view } })
    const place = page.locator('.hud-flow__empty').first(), again = place.getByRole('button')
    await again.waitFor()
    const [button, words] = [await again.boundingBox(), await place.locator('> :first-child').boundingBox()]
    assert.ok(button.height <= 44 && button.width >= button.height, JSON.stringify(button))
    assert.ok(button.y >= words.y + words.height && button.y - words.y - words.height <= 12, JSON.stringify({ button, words }))
    await again.click()
    await page.waitForTimeout(300)
    assert.equal(await place.count(), 1)
  }
  assert.deepEqual(errors, [])
})

test('a Hebrew paragraph reads from the right inside an English answer, and one Hebrew subject keeps its place in the list', { timeout: limit(60000) }, async ({ signal }) => {
  const errors = []
  const text = 'Here is the text I prepared:\n\n\u05d4\u05d9\u05d9 \u05e8\u05d5\u05d1\u05df,\n\n\u05d0\u05e0\u05d7\u05e0\u05d5 \u05e2\u05d5\u05de\u05d3\u05d9\u05dd \u05dc\u05d4\u05e9\u05d9\u05e7 \u05d0\u05ea Core 0.\n\n1. **Kalmex morning check**\n\n- From: Dana\n- To: Noa\n- Time: 20:17\n\n'
    + '2. **\u05d0\u05d9\u05dc\u05df \u05d4\u05d9\u05d5\u05d7\u05e1\u05d9\u05df \u05de\u05d5\u05db\u05df!**\n\n- One\n- \u05e9\u05ea\u05d9\u05d9\u05dd\n- Three\n\nAll in Hebrew:\n\n- \u05d0\u05d7\u05ea\n- \u05e9\u05ea\u05d9\u05d9\u05dd\n- \u05e9\u05dc\u05d5\u05e9'
  const frames = [received(1, 'q1', 'Prepare it.'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }), ev(3, 'answer.committed', 'q1', { kind: 'answer', text }),
    ev(4, 'request.state', 'q1', { state: 'answered' })]
  for await (const { page } of browserSession({ width: 1366, height: 768 }, errors, {
    fixturePath: '/home-layout-test.html', signal, launchArgs: ['--disable-webgl'],
  })) {
    await page.evaluate(args => window.__show(args), { frames, chat: true, setup: { view } })
    await page.getByText('All in Hebrew:').waitFor()
    // where the letters of each line really stand: from its first to its last letter
    const lines = await page.evaluate(() => [...document.querySelectorAll('[data-testid="chat2-answer-text"] :is(p, li)')].map(el => {
      const range = document.createRange(); range.selectNodeContents(el)
      const r = range.getBoundingClientRect(), box = el.parentElement.getBoundingClientRect()
      return { text: el.textContent, left: r.left - box.left, right: box.right - r.right, mark: getComputedStyle(el).direction }
    }))
    const of = words => lines.find(l => l.text.includes(words))
    for (const words of ['Here is the text', 'Kalmex morning', 'From: Dana', '\u05d9\u05d5\u05d7\u05e1\u05d9\u05df', 'One', '\u05e9\u05ea\u05d9\u05d9\u05dd', 'All in Hebrew']) {
      assert.ok(of(words).left < 60 && of(words).right > 100, words + JSON.stringify(of(words)))
    }
    for (const words of ['\u05d4\u05d9\u05d9', 'Core 0', '\u05d0\u05d7\u05ea', '\u05e9\u05dc\u05d5\u05e9']) assert.ok(of(words).right < 60 && of(words).left > 100, words + JSON.stringify(of(words)))
    // the comma after the greeting stands at its end, on the left
    const comma = await page.evaluate(() => { const p = [...document.querySelectorAll('[data-testid="chat2-answer-text"] p')].find(el => el.textContent.endsWith(',')), node = p.firstChild
      const at = i => { const r = document.createRange(); r.setStart(node, i); r.setEnd(node, i + 1); return r.getBoundingClientRect().left }
      return at(node.length - 1) < at(0) })
    assert.ok(comma)
  }
  assert.deepEqual(errors, [])
})
