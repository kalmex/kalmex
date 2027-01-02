// The command deck in a real browser: every state of a number and every press, on a computer and a phone; no word cut,
// nothing over anything, and nothing moves when the numbers arrive. The answers are made up (deckCases.mjs).
import test from 'node:test'
import assert from 'node:assert/strict'
import { browserSession } from '../../hud/chat2/exchangeBrowser.mjs'
import { NOW, FULL, FIRST_DAY, ZERO, READING, UNKNOWN, MAILS, HEAVY, HEAVY_MAILS, withNumbers } from './deckCases.mjs'
import { limit } from '../../testLimit.mjs'

const computer = { width: 1366, height: 768 }
const phone = { width: 390, height: 844 }
const KEYS = ['mails', 'calendar', 'tasks', 'waiting', 'ai_cost']

/** In the page: words of Kalmex that are cut, parts that lie over each other, and what runs out sideways. */
function faults() {
  const found = [], seen = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible'
  const box = el => el.getBoundingClientRect(), name = el => `${el.tagName}[${[...el.attributes].filter(a => a.name.startsWith('data-')).map(a => a.name).join()}] "${el.textContent.slice(0, 30)}"`
  const deck = document.querySelector('[data-deck-page]')
  if (document.documentElement.scrollWidth > innerWidth) found.push(`the page is ${document.documentElement.scrollWidth} wide`)
  for (const el of deck.querySelectorAll('[data-cell-label], [data-cell-figure], [data-cell-line] > *, [data-cell-press], [data-list-head] h3, [data-list-values] > *, [data-mail-when], [data-mail-does] > *, [data-lite-head] > *, [data-hour-mark] bdi, .k-label')) {
    if (!seen(el) || el.matches('[data-name], [data-missing]')) continue      // somebody's own words may end in dots
    const at = box(el), cell = box(el.closest('[data-number], [data-lite-part], [data-mail], [data-list], [data-deck-day], .k-win__bar'))
    if (at.left < cell.left - 1 || at.right > cell.right + 1 || at.bottom > cell.bottom + 1) found.push(`runs out: ${name(el)}`)
    if (el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflow !== 'visible') found.push(`cut: ${name(el)}`)
  }
  const parts = [...deck.querySelectorAll('[data-cell-label], [data-cell-figure], [data-cell-line], [data-cell-press], [data-entry], [data-hour-mark] bdi, [data-day-now] bdi, [data-deck-day] .k-label, [data-day-more], [data-lite-head] > *, [data-lite-link], [data-list-head] > *, [data-mail-open], [data-mail-does] > *, .k-win__bar button, [data-deck-name], [data-deck-now], .k-win__handle')]
    .filter(el => seen(el) && el.textContent + el.querySelectorAll('svg').length)
  parts.forEach((a, i) => parts.slice(i + 1).forEach(b => {
    if (a.contains(b) || b.contains(a)) return
    const x = box(a), y = box(b)
    if (Math.min(x.right, y.right) - Math.max(x.left, y.left) > 1.5 && Math.min(x.bottom, y.bottom) - Math.max(x.top, y.top) > 1.5) found.push(`${name(a)} lies over ${name(b)}`)
  }))
  return found
}

/** In the page: where every part of the deck stands that must not move. */
const places = () => Object.fromEntries([...document.querySelectorAll('[data-number], [data-cell-label], [data-deck-day], [data-lite], [data-lite-part], [data-deck-page] .k-win__bar')]
  .map((el, i) => { const r = el.getBoundingClientRect(); return [i + (el.dataset.number || ''), [r.left, r.top, r.width, r.height].map(Math.round).join()] }))

test('the command deck: states, presses, lists, keyboard, no jump, computer and phone', { timeout: limit(240000) }, async () => {
  const problems = []
  for await (const { page } of browserSession(computer, problems, { fixturePath: '/deck-test.html' })) {
    page.on('console', message => { if (message.type() === 'error') problems.push(message.text().slice(0, 200)) })
    await page.clock.setFixedTime(new Date(NOW))
    const show = async (props, size = computer) => {
      await page.setViewportSize(size)
      await page.evaluate(props => window.__show(props), { mails: MAILS, ...props })
      await page.getByTestId('saved-deck').waitFor()
      if (!props.hold && props.today !== READING) await page.locator(`[data-number]:not([aria-busy])`).first().waitFor()
      await page.evaluate(() => document.fonts.ready)
    }
    const onPhone = props => show({ phone: true, landing: true, ...props }, phone)
    const cell = key => page.locator(`[data-number="${key}"]`)
    const press = key => page.locator(`button[data-number="${key}"]`).click()
    const words = async selector => (await page.locator(selector).innerText()).replace(/\s+/g, ' ').replace(' ,', ',').trim()
    const went = where => page.waitForFunction(where => window.went() === where, where, { timeout: 5000 }).catch(async () => { throw new Error(`expected ${where}, is at ${await page.evaluate(() => window.went())}`) })
    const clean = async what => { for (const fault of await page.evaluate(faults)) problems.push(`${what}: ${fault}`) }
    const button = name => page.getByRole('button', { name, exact: true })
    const calls = () => page.evaluate(() => window.calls)
    const row = id => page.locator(`[data-mail="${id}"]`)

    // ---- the closed board
    await show({ today: FULL })
    assert.match(await words('[data-number="mails"]'), /^Mails to answer 7 3 wait longer than two days Answer them$/)
    assert.match(await words('[data-number="calendar"]'), /^In the calendar today 3 Next: Call the school, 11:00 See the day$/)
    assert.match(await words('[data-number="tasks"]'), /^Tasks today 5 1 is late: Renew the insurance Do the late one$/)
    assert.match(await words('[data-number="waiting"]'), /^Waits for your yes 2 A mail and a calendar entry Look at them$/)
    assert.match(await words('[data-number="ai_cost"]'), /^AI cost today \$1\.18 \$21\.40 of \$50 this month See what cost it$/)
    assert.deepEqual(await page.locator('[data-tone]').evaluateAll(cells => cells.map(c => [c.dataset.number, c.dataset.tone])), [['mails', 'late'], ['tasks', 'late'], ['waiting', 'waits']])
    assert.equal(await page.locator('[data-deck-page] .k-btn--main').count(), 1, 'one glowing button')
    assert.equal(await page.locator('[data-lite-link]').getAttribute('href'), 'https://kalmex.ai')
    assert.equal(await words('[data-lite]'), 'Money Lite Social media Lite Quotes and invoices Lite See Lite (opens in a new tab)'.replace(' (opens in a new tab)', await page.locator('[data-lite-link] .k-sr-only').innerText().then(x => ' ' + x.trim())))
    assert.equal(await words('[data-day-head]'), 'TODAY', 'the next hour is said once, above')
    for (const size of [computer, { width: 1920, height: 1080 }, { width: 1240, height: 700 }, { width: 1024, height: 700 }, { width: 1000, height: 640 }, { width: 768, height: 1024 }]) {
      await show({ today: FULL }, size)
      await clean(`the board at ${size.width}`)
      await show({ today: HEAVY }, size)
      await clean(`a full day at ${size.width}`)
    }

    // ---- what each press does
    await show({ today: FULL }); await press('tasks'); await went('/tasks?task=t1')
    await show({ today: FULL }); await press('waiting'); await went('/chat?open=c9&request=r9')
    await show({ today: withNumbers({ waiting: { state: 'ok', count: 1, kinds: ['question'], newest: null } }) })
    assert.match(await words('[data-number="waiting"]'), /1 A question Look at it$/)
    await press('waiting'); await went('work:waiting')
    await show({ today: FULL }); await press('ai_cost'); await went('usage')
    await show({ today: FULL }); await page.getByTestId('deck-chat').click(); await went('/chat')
    await show({ today: FULL }); await page.locator('[data-entry="t2"]').click(); await went('/tasks?task=t2')
    await show({ today: FULL })
    assert.equal(await page.locator('[data-entry="e2"]').getAttribute('href'), 'https://calendar.google.com/calendar/event?eid=e2')
    assert.equal(await page.locator('[data-entry="e2"]').getAttribute('target'), '_blank')
    await show({ today: FULL }); await button('Close').click(); await went('/')

    // ---- states of a number
    await show({ today: FIRST_DAY })
    assert.equal(await words('[data-number="mails"]'), 'Mails to answer Connect')
    assert.equal(await words('[data-number="tasks"]'), 'Tasks today 0 Nothing planned')
    assert.equal(await page.locator('div[data-number="tasks"][data-calm], div[data-number="waiting"][data-calm]').count(), 2, 'a zero is calm and has no press')
    await clean('the first day'); await press('mails'); await went('connections')
    await show({ today: ZERO })
    assert.equal(await page.locator('button[data-number]').count(), 0)
    assert.equal(await page.locator('[data-tone]').count(), 0)
    await clean('all zero')
    await show({ today: UNKNOWN })
    assert.equal(await words('[data-number="mails"]'), 'Mails to answer Could not read Again')
    await clean('could not be read')
    await page.evaluate(today => { window.answers.today = today }, FULL)
    await press('mails')
    await page.locator('[data-number="mails"][data-tone="late"]').waitFor()
    await show({ today: 'service_failing' })
    await page.locator('[data-word]').nth(4).waitFor()
    assert.equal(await page.locator('[data-word]').count(), 5, 'nothing answered: no number is drawn as 0')
    // a day that was read and could not be read again says from when it is, in the one place of the time; a phone without any
    // reading does not say "Nothing planned"
    for (const [draw, name] of [[show, 'computer'], [onPhone, 'phone']]) {
      await draw({ today: ZERO })
      const before = await page.evaluate(places)
      await page.evaluate(() => { window.answers.today = 'service_failing'; document.dispatchEvent(new Event('visibilitychange')) })
      await page.locator('[data-as-of]').waitFor()
      assert.match(await words('[data-as-of]'), /^As of \d\d:\d\d$/)
      assert.equal(await page.locator('[data-deck-now]').count(), 1)
      assert.equal(await words('[data-number="tasks"]'), 'Tasks today 0 Nothing planned')
      assert.deepEqual(await page.evaluate(places), before, `${name}: only the time changed`)
      await clean(`${name}: the numbers of before`)
      await page.evaluate(today => { window.answers.today = today; document.dispatchEvent(new Event('visibilitychange')) }, FULL)
      await page.locator('[data-as-of]').waitFor({ state: 'detached' })
    }
    await onPhone({ today: 'service_failing' })
    await page.locator('[data-word]').nth(4).waitFor()
    assert.equal(await words('[data-day-none]'), 'Could not read')
    await show({ today: { ...FULL, numbers: FULL.numbers.map(n => (n.key === 'ai_cost' ? { ...n, state: 'not_yours' } : n)) } })
    assert.equal(await page.locator('[data-number]').count(), 4, 'a number this person may not see is left out')

    // ---- nothing moves when the numbers arrive, and the last ones stand when the deck is opened again
    for (const [draw, name] of [[show, 'computer'], [onPhone, 'phone']]) {
      for (const [today, what] of [[FULL, 'full'], [FIRST_DAY, 'first day'], [ZERO, 'zero'], [HEAVY, 'heavy']]) {
        await draw({ today, hold: true })
        await page.locator('[data-number][aria-busy]').first().waitFor()
        const before = await page.evaluate(places)
        await page.evaluate(() => window.release())
        await page.locator('[data-number]:not([aria-busy])').first().waitFor()
        await page.waitForTimeout(80)
        assert.deepEqual(await page.evaluate(places), before, `${name}, ${what}: something moved when the numbers arrived`)
      }
      await draw({ today: FULL })
      await draw({ today: withNumbers({ mails: { state: 'ok', count: 8, late: 3, unread: 13 } }), hold: true, keep: true })
      assert.equal(await cell('mails').locator('[data-cell-figure]').innerText(), '7', `${name}: the last number stands at once`)
      const before = await page.evaluate(places)
      await page.evaluate(() => window.release())
      await page.waitForFunction(() => document.querySelector('[data-number="mails"] [data-cell-figure]').innerText === '8')
      assert.deepEqual(await page.evaluate(places), before, `${name}: only the figure changed`)
    }
    // a number on its way is asked for again
    await show({ today: READING })
    await page.evaluate(today => { window.answers.today = today }, FULL)
    await page.locator('[data-number="mails"][data-tone="late"]').waitFor({ timeout: 6000 })

    // ---- the mails
    await show({ today: FULL }); await press('mails'); await went('deck:mails')
    await row('m7').waitFor()
    assert.equal(await cell('mails').getAttribute('aria-expanded'), 'true')
    assert.equal(await page.locator('[data-mail]').count(), 7, 'the number is what its list holds')
    assert.deepEqual(await page.locator('[data-deck-page] .k-btn--main').allInnerTexts(), ['Draft the other 6'], 'one glowing button')
    assert.deepEqual(await page.locator('[data-mail-when]').allInnerTexts(), ['4 days', '3 days', '3 days', 'Yesterday', 'Yesterday', '08:52', '09:40'])
    await clean('the mails')
    await row('m2').getByRole('button', { name: 'Draft a reply' }).click()
    await row('m2').getByText('Writing').waitFor()
    assert.deepEqual(await calls(), [['POST', '/deck/mails/m2/draft']])
    await row('m3').getByRole('button', { name: 'Later' }).click()
    await row('m3').getByText('Tomorrow').waitFor()
    assert.deepEqual((await calls()).at(-1), ['POST', '/deck/mails/m3/later'])
    await row('m3').getByRole('button', { name: 'Undo' }).click()
    await row('m3').getByText('Draft a reply').waitFor()
    assert.deepEqual((await calls()).at(-1), ['DELETE', '/deck/mails/m3/later'])
    // the server lists a waiting draft; a put off mail that it leaves out keeps its place until the list is closed
    await row('m4').getByRole('button', { name: 'Later' }).click()
    await page.evaluate(mails => { window.answers.mails = mails }, { ...MAILS, rows: MAILS.rows.filter(r => r.id !== 'm4').map(r => (r.id === 'm2' ? { ...r, draft: { state: 'waiting', chat_id: 'c1', request_id: 'r-m2' } } : r)) })
    await row('m2').getByText('Draft ready').waitFor({ timeout: 8000 })
    assert.deepEqual(await page.locator('[data-mail]').evaluateAll(rows => rows.map(r => r.dataset.mail)), ['m1', 'm2', 'm3', 'm4', 'm5', 'm6', 'm7'])
    await page.getByTestId('deck-draft-all').click()
    await page.waitForFunction(() => window.calls.filter(c => c[1].endsWith('/draft')).length === 5)
    assert.deepEqual((await calls()).filter(c => c[1].endsWith('/draft')).map(c => c[1].split('/')[3]), ['m2', 'm3', 'm5', 'm6', 'm7'], 'every other mail once, none of the drafted or put off ones')
    await row('m5').locator('[data-mail-does] button').click(); await went('/chat?open=c1&request=r-m5')
    // the whole row is a press: a waiting draft leads to its card, another mail opens its words
    await show({ today: FULL }); await press('mails'); await row('m1').locator('[data-mail-open]').click(); await went('/chat?open=c1&request=r1')
    await show({ today: HEAVY, mails: HEAVY_MAILS }); await press('mails'); await row('h0').waitFor()
    await clean('fifty mails')
    assert.equal(await words('[data-list-values]'), 'workshop@example.com could not be read 1204 unread in all', 'no count of the late ones while the mailbox is still read')
    assert.equal(await words('[data-number="mails"]'), 'Mails to answer 50+ 1204 unread Answer them')
    assert.equal(await cell('mails').getAttribute('data-tone'), null)
    const low = (await row('h0').boundingBox()).height
    await row('h0').locator('[data-mail-open]').click()
    assert.ok((await row('h0').boundingBox()).height > low)
    // a press the server refuses says so and can be pressed again
    await show({ today: FULL }); await press('mails'); await row('m2').waitFor()
    await page.evaluate(() => { window.answers.refuse = 503 })
    await row('m2').getByRole('button', { name: 'Draft a reply' }).click()
    await row('m2').getByText('Did not start').waitFor()
    await row('m2').getByRole('button', { name: 'Draft a reply' }).waitFor()
    await row('m3').getByRole('button', { name: 'Later' }).click()
    await row('m3').getByRole('button', { name: 'Later' }).waitFor()
    // a mail answered elsewhere meanwhile is no fault: it leaves the list
    await page.evaluate(mails => { window.answers.refuse = 404; window.answers.mails = mails }, { ...MAILS, rows: MAILS.rows.filter(r => r.id !== 'm5') })
    await row('m5').getByRole('button', { name: 'Draft a reply' }).click()
    await row('m5').waitFor({ state: 'detached' })
    // the mails that could not be read, said by the server itself
    await show({ today: FULL, mails: { state: 'unknown', rows: [], more: false } }); await press('mails')
    await page.locator('[data-list-none]').getByText('Could not read').waitFor()
    // and a server that does not answer
    await show({ today: FULL, mails: 'service_failing' }); await press('mails')
    await page.locator('[data-list-none]').getByText('Could not read').waitFor()
    await page.evaluate(mails => { window.answers.mails = mails }, MAILS)
    await page.locator('[data-list-none]').getByRole('button', { name: 'Again' }).click(); await row('m1').waitFor()

    // ---- closing: the arrow, a second press, Escape; then the deck itself
    await button('Back to the numbers').click(); await went('/deck'); await page.locator('[data-lite]').waitFor()
    assert.equal(await page.evaluate(() => document.activeElement.dataset.number), 'mails', 'the keyboard is back at its number')
    // a second press on the same button counts after the kit's short press time (its guard against a double click)
    const moment = () => page.waitForTimeout(350)
    await press('mails'); await went('deck:mails'); await moment(); await press('mails'); await went('/deck'); await moment()
    await page.keyboard.press('Enter'); await went('deck:mails')
    await page.keyboard.press('Escape'); await went('/deck')
    await page.waitForFunction(() => document.activeElement?.dataset.number === 'mails')          // the list gives the keyboard back after it closed
    await page.keyboard.press('ArrowRight')
    assert.equal(await page.evaluate(() => document.activeElement.dataset.number), 'calendar')
    await page.keyboard.press('Enter'); await went('deck:day')
    assert.equal(await words('[data-list-values]'), '3 in the calendar 1 task')
    assert.equal(await page.locator('[data-list="day"] [data-entry]').count(), 4)
    await clean('the day')
    await page.locator('[data-list] [data-entry="t2"]').click(); await went('/tasks?task=t2')
    await show({ today: FULL }); await page.locator('[data-number="mails"]').focus(); await page.keyboard.press('Escape'); await went('/')

    // ---- right to left: the first number is on the right, the arrow keys follow
    await show({ today: FULL, language: 'ar-XB' })
    await page.waitForFunction(() => document.documentElement.dir === 'rtl')
    assert.ok((await cell('mails').boundingBox()).x > (await cell('ai_cost').boundingBox()).x)
    assert.ok((await page.locator('[data-entry="e1"]').boundingBox()).x > (await page.locator('[data-entry="e3"]').boundingBox()).x)
    await clean('right to left')
    await page.locator('[data-number="mails"]').focus(); await page.keyboard.press('ArrowLeft')
    assert.equal(await page.evaluate(() => document.activeElement.dataset.number), 'calendar')

    // ---- a phone, where the deck is the home
    for (const [today, what] of [[FULL, 'full'], [FIRST_DAY, 'first day'], [ZERO, 'zero'], [UNKNOWN, 'could not be read'], [HEAVY, 'heavy']]) {
      await onPhone({ today }); await clean(`phone, ${what}`)
      await show({ today, phone: true, landing: true }, { width: 360, height: 740 }); await clean(`small phone, ${what}`)
    }
    await onPhone({ today: FULL, ai: { state: 'no_key', can_add_key: true } })
    assert.equal(await button('Close').count(), 0, 'nothing is behind the home')
    await page.getByTestId('ai-line-button').click(); await went('models')
    await onPhone({ today: FULL })
    assert.deepEqual(await page.locator('[data-day-row]').allInnerTexts().then(rows => rows.map(r => r.replace(/\s+/g, ' ').trim())).then(rows => rows.map(r => r.replace(/ ?\(?[Oo]pens in a new tab\)?/, ''))), ['11:00 Call the school 1 h', '13:00 Fit the gate on Mill Lane 2.5 h', '16:00 Order the steel Task'])
    for (const [id, where] of [['business-switcher', 'businesses'], ['deck-profile', 'settings:business-profile'], ['deck-tasks', '/tasks'], ['deck-work', 'work']]) {
      await onPhone({ today: FULL }); await page.getByTestId('deck-menu-btn').click(); await page.getByTestId(id).click(); await went(where)
    }
    await onPhone({ today: FULL }); await page.getByTestId('deck-chat').click(); await went('/chat')
    await onPhone({ today: FULL }); await press('mails'); await row('m7').waitFor()
    assert.equal(await page.locator('[data-numbers]').count(), 0)
    await clean('phone, the mails')
    const small = await page.locator('[data-deck-page] button').evaluateAll(all => all.filter(b => b.getBoundingClientRect().height < 43.5).map(b => b.textContent || b.getAttribute('aria-label')))
    assert.deepEqual(small, [], 'a finger needs 44 px')
    await button('Back').click(); await went('/'); await page.locator('[data-numbers]').waitFor()
    await page.locator('[data-day-head] button').click(); await went('deck:day')
    assert.equal(await page.locator('[data-list] [data-entry]').count(), 4)
    for (const key of KEYS) assert.equal(await cell(key).count(), 0)
  }
  assert.deepEqual([...new Set(problems)], [])
})
