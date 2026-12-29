// The task week in a real browser: every way a task is opened, added, moved, ticked and deleted, on a computer and a phone,
// and the window of one task with its place in the calendar.
import test from 'node:test'
import assert from 'node:assert/strict'
import { join } from 'node:path'
import { browserSession } from '../../hud/chat2/exchangeBrowser.mjs'
import { ev, received } from '../../hud/chat2/eventFakes.mjs'
import { limit } from '../../testLimit.mjs'

const shots = process.env.KALMEX_TASK_SHOTS      // a folder: a picture of the week at every size
const computer = { width: 1366, height: 768 }
const phone = { width: 375, height: 812 }
const task = (id, title, day, due_time = null, status = 'proposed') =>
  ({ id, title, due_date: day ? `2026-12-${day}` : null, due_time, status })
const tasks = [
  task('service', 'Book the machine service'),
  task('paper', 'Buy printer paper'),
  task('call', 'Call the insurance company', 20, '09:00:00', 'done'),
  task('insurance', 'Renew the insurance', 23),
  task('bank', 'Call the bank', 24, '10:00:00'),
  task('supplier', 'Pay the supplier', 24, '10:30:00', 'in_progress'),
  task('visit', 'Machine service visit', 24, '13:00:00'),
  task('sheets', 'Order 20 sheets of 3 mm aluminium', 25),
  task('profile', 'Fill in the business profile', 25, '09:00:00'),
  task('offer', 'Prepare the full offer for the hospital with every drawing and the prices of three suppliers', 26, '12:00:00'),
  task('gone', 'Removed from the list', 26, '09:00:00', 'dismissed'),
]

test('the task week: open, add, drag, tick, delete, keyboard, weeks and the phone', { timeout: limit(180000) }, async () => {
  const problems = []
  for await (const { page } of browserSession(computer, problems, { fixturePath: '/task-week-test.html' })) {
    await page.clock.setFixedTime(new Date('2026-12-24T10:26:00Z'))
    const show = async (size = computer, props = {}) => {
      await page.setViewportSize(size)
      await page.evaluate(props => window.__show(props), { tasks, ...props })
      await page.getByTestId('tasks-screen').waitFor()
      await page.evaluate(() => document.fonts.ready)
      if (shots && !props.taskId) await page.screenshot({ path: join(shots, `task-week-${size.width}.png`) })
    }
    const tile = id => page.locator(`[data-task-id="${id}"]`)
    const slot = (day, hour) => page.locator(`${hour ? `[data-hour="${hour}"]` : '[data-anytime]'} [data-task-slot="2026-12-${day}"]`)
    const button = name => page.getByRole('button', { name, exact: true })
    const text = selector => page.locator(selector).innerText()
    const lastChange = () => page.evaluate(() => window.calls.at(-1))
    const focused = () => page.evaluate(() => document.activeElement.getAttribute('aria-label'))
    const name = page.locator('input[aria-label="Task name"]')
    const detail = page.locator('[data-k-id="task-detail"]')

    await show()
    assert.equal(await tile('gone').count(), 0, 'a task removed from the list')
    assert.equal(await text('[data-week-range]'), '20 - 26 Dec 2026')
    assert.equal(await text('[data-week-count]'), '8 this week - 1 overdue')
    assert.equal(await page.locator('[data-late]').count(), 1)
    assert.equal(await text('[data-now-time]'), '10:26')

    await tile('visit').click()
    await button('Mark done').click()
    await page.locator('[data-complete] [data-task-id="visit"]').waitFor()
    assert.deepEqual(await lastChange(), ['PATCH', '/tasks/visit', { status: 'done' }])
    await detail.waitFor({ state: 'detached' })
    await tile('visit').click()
    await button('Open again').click()
    await button('Mark done').waitFor()
    assert.deepEqual(await lastChange(), ['PATCH', '/tasks/visit', { status: 'proposed' }])
    await page.keyboard.press('Escape')

    await slot(26, '15:00').locator('[data-add-slot]').click()
    await name.fill('Send the invoice')
    await button('Add').click()
    await slot(26, '15:00').locator('[data-task-id="new"]').waitFor()
    assert.deepEqual(await lastChange(), ['POST', '/tasks', { title: 'Send the invoice', due_date: '2026-12-26', due_time: '15:00' }])

    await tile('profile').dragTo(slot(22, '14:00'))
    await slot(22, '14:00').locator('[data-task-id="profile"]').waitFor()
    assert.deepEqual(await lastChange(), ['PATCH', '/tasks/profile', { due_date: '2026-12-22', due_time: '14:00' }])

    await tile('service').dragTo(slot(24))
    await slot(24).locator('[data-task-id="service"]').waitFor()
    assert.deepEqual(await lastChange(), ['PATCH', '/tasks/service', { due_date: '2026-12-24', due_time: null }])

    await tile('paper').click()
    await button('Delete').click()
    await page.getByText('Delete?', { exact: true }).waitFor()
    await button('Keep').click()
    await button('Mark done').waitFor()
    await button('Delete').click()
    assert.equal((await lastChange())[0], 'PATCH', 'nothing is deleted before the question is answered')
    await button('Delete').click()
    await tile('paper').waitFor({ state: 'detached' })
    assert.deepEqual(await lastChange(), ['DELETE', '/tasks/paper', { confirm: true }])
    assert.equal(await page.locator('[data-undated]').count(), 0)

    // the keyboard: Enter goes into the hours, the arrows walk them, Enter opens the place, Escape closes only the form
    await show()
    await page.locator('[data-task-scroll]').focus()
    await page.keyboard.press('Enter')
    const first = await focused()
    await page.keyboard.press('ArrowRight')
    assert.notEqual(await focused(), first)
    await page.keyboard.press('Enter')
    await name.waitFor()
    await page.keyboard.press('Escape')
    await name.waitFor({ state: 'detached' })
    assert.equal(await page.evaluate(() => window.went), null)

    await button('Next week').click()
    assert.equal(await text('[data-week-range]'), '27 Dec 2026 - 2 Jan 2027')
    assert.equal(await text('[data-week-count]'), 'No tasks this week')
    await button('Today').click()
    assert.equal(await text('[data-week-range]'), '20 - 26 Dec 2026')
    await page.keyboard.press('Escape')
    assert.equal(await page.evaluate(() => window.went), 'close')

    await show(computer, { taskId: 'visit', editDate: true })
    await detail.waitFor()
    assert.equal(await page.locator('[data-highlighted] [data-task-id="visit"]').count(), 1)

    // two tasks in one hour: one line each, in the height of one hour, the title up to the end of its row
    for (const width of [1366, 1024, 960]) {
      await show({ width, height: 768 })
      const rows = await page.evaluate(() => ['bank', 'supplier'].map(id => {
        const face = document.querySelector(`[data-task-id="${id}"] > .k-in`)
        const words = face.querySelector('[data-task-text]')
        const { paddingInlineEnd, borderInlineEndWidth } = getComputedStyle(face)
        return { cut: words.scrollWidth > words.clientWidth, line: getComputedStyle(words).whiteSpace,
          unused: Math.round(face.getBoundingClientRect().right - parseFloat(paddingInlineEnd) - parseFloat(borderInlineEndWidth) - words.getBoundingClientRect().right) }
      }))
      for (const row of rows) {
        assert.equal(row.line, 'nowrap')
        if (row.cut) assert.ok(row.unused <= 1, `${width}: a cut title leaves ${row.unused} px of its row unused`)
      }
      if (width === 1366) assert.deepEqual(rows.map(row => row.cut), [false, false])
      assert.equal(await page.locator('[data-hour="10:00"]').evaluate(row => row.offsetHeight), 44)
      assert.equal(await page.evaluate(() => [...document.querySelectorAll('.k-win__bar, .k-win__body, [data-task-scroll]')]
        .some(area => area.scrollWidth > area.clientWidth + 1)), false, `${width}: nothing runs out sideways`)
    }

    await show(phone)
    assert.equal(await text('[data-week-range]'), 'Thu 24 Dec 2026')
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), phone.width)
    await button('Next day').click()
    assert.equal(await text('[data-week-range]'), 'Fri 25 Dec 2026')
    await tile('profile').click()
    await button('Mark done').click()
    await page.locator('[data-complete] [data-task-id="profile"]').waitFor()
    assert.deepEqual(await lastChange(), ['PATCH', '/tasks/profile', { status: 'done' }])
  }
  assert.deepEqual(problems, [])
})

test('the window of one task: two presses for tomorrow, exact times, its name, its place in the calendar', { timeout: limit(180000) }, async () => {
  const problems = []
  for await (const { page } of browserSession(computer, problems, { fixturePath: '/task-week-test.html' })) {
    await page.clock.setFixedTime(new Date('2026-12-24T10:26:00Z'))
    const detail = page.locator('[data-k-id="task-detail"]')
    const show = async (props = {}, size = computer, id = 'visit') => {
      await page.setViewportSize(size)
      await page.evaluate(props => window.__show(props), { tasks, taskId: id, editDate: true, ...props })
      await detail.waitFor()
      await page.waitForFunction(() => document.activeElement?.hasAttribute('data-focus-first'))
      await page.evaluate(() => document.fonts.ready)
    }
    const calls = () => page.evaluate(() => window.calls)
    const button = name => detail.getByRole('button', { name, exact: true })
    const day = number => detail.locator(`[data-day="2026-12-${number}"]`)
    const hour = value => detail.locator(`[data-hour-choice="${value}"]`)
    const line = detail.locator('[data-task-when] button')
    const row = detail.locator('[data-task-calendar]')
    const toggle = detail.getByRole('switch')
    const pressed = locator => locator.getAttribute('aria-pressed')
    const refuse = text => page.evaluate(text => { window.__refuse = text ? new RegExp(text) : null }, text)
    const eventually = async (read, wanted) => {
      let got
      for (let i = 0; i < 160; i++) { got = await read(); if (got === wanted) return; await page.waitForTimeout(50) }
      assert.equal(got, wanted)
    }

    // tomorrow at ten: two presses, each saved at once
    await show()
    assert.equal(await line.innerText(), 'Thursday 24 Dec, 13:00')
    assert.deepEqual(await detail.locator('[data-day]').evaluateAll(all => all.map(one => one.dataset.day.slice(5))),
      ['12-24', '12-25', '12-26', '12-27', '12-28', '12-29', '12-30'])
    assert.equal(await detail.locator('[data-hour-choice]').count(), 12)
    const height = () => detail.evaluate(el => el.getBoundingClientRect().height)
    const before = await height()
    await day(25).click()
    await hour('10').click()
    assert.deepEqual(await calls(), [['PATCH', '/tasks/visit', { due_date: '2026-12-25', due_time: '13:00' }],
      ['PATCH', '/tasks/visit', { due_date: '2026-12-25', due_time: '10:00' }]])
    assert.equal(await line.innerText(), 'Friday 25 Dec, 10:00')
    assert.equal(await height(), before, 'nothing moves')
    await page.locator('[data-hour="10:00"] [data-task-slot="2026-12-25"] [data-task-id="visit"]').waitFor()     // the week behind goes along
    await hour('10').click()
    assert.deepEqual((await calls()).at(-1)[2], { due_date: '2026-12-25', due_time: null })
    assert.equal(await line.innerText(), 'Friday 25 Dec')

    // a task of an older day, and one without a day
    await show({}, computer, 'call')
    assert.equal(await detail.locator('[data-day]').first().getAttribute('data-day'), '2026-12-20')
    assert.equal(await detail.locator('[data-day]').count(), 7)
    await day(24).click()
    assert.equal(await detail.locator('[data-day]').first().getAttribute('data-day'), '2026-12-20', 'the row stands still')
    await show({}, computer, 'paper')
    assert.equal(await line.innerText(), 'No date')
    assert.equal(await toggle.getAttribute('aria-disabled'), 'true')
    await toggle.click({ force: true })
    assert.deepEqual(await calls(), [])
    await hour('11').click()
    assert.deepEqual((await calls()).at(-1)[2], { due_date: '2026-12-24', due_time: '11:00' })

    // what is not saved comes back, and one short word says so
    await show()
    await refuse('PATCH')
    await day(27).click()
    await detail.getByText('Not saved', { exact: true }).waitFor()
    assert.equal(await pressed(day(24)), 'true')
    assert.equal(await line.innerText(), 'Thursday 24 Dec, 13:00')
    await refuse('')
    await day(27).click()
    await eventually(() => detail.getByText('Not saved', { exact: true }).count(), 0)
    assert.equal(await pressed(day(27)), 'true')

    // any day, any minute; the row takes the day in; Escape closes only the fields
    await line.click()
    const date = detail.locator('input[aria-label="Due date"]')
    const time = detail.locator('input[aria-label="Time"]')
    assert.equal(await date.evaluate(el => el === document.activeElement), true)
    await date.fill('2027-02-03')
    await time.fill('21:20')
    await time.press('Enter')
    await date.waitFor({ state: 'detached' })
    await eventually(() => line.innerText(), 'Wednesday 3 Feb, 21:20')
    assert.deepEqual((await calls()).at(-1)[2], { due_date: '2027-02-03', due_time: '21:20' })
    assert.equal(await detail.locator('[data-day]').last().getAttribute('data-day'), '2027-02-03')
    await line.click()
    await page.keyboard.press('Escape')
    await date.waitFor({ state: 'detached' })
    assert.equal(await detail.count(), 1)

    // the name: in place, Enter keeps it, Escape does not
    const name = detail.locator('input[aria-label="Task name"]')
    await button('Machine service visit').click()
    await name.fill('Visit of the service')
    await name.press('Enter')
    await button('Visit of the service').waitFor()
    assert.deepEqual((await calls()).at(-1), ['PATCH', '/tasks/visit', { title: 'Visit of the service' }])
    const asked = (await calls()).length
    await button('Visit of the service').click()
    await name.fill('Something else')
    await page.keyboard.press('Escape')
    await button('Visit of the service').waitFor()
    assert.equal((await calls()).length, asked)

    // the hours that are taken arrive behind the open window and move nothing; they can be chosen
    await show({ calendar: { taken: { '2026-12-24': [9, 13], '2026-12-25': [10] } } })
    await hour('09').and(page.locator('[data-taken]')).waitFor()
    assert.equal(await height(), before)
    assert.equal(await hour('10').getAttribute('data-taken'), null)
    assert.equal(await hour('09').getAttribute('aria-label'), '09:00, taken')
    await day(25).click()
    assert.equal(await hour('10').getAttribute('data-taken'), 'true')
    await hour('10').click()
    assert.equal(await pressed(hour('10')), 'true')

    // into the calendar with what stands on the screen; pressed twice it is asked once; it goes along; and out again
    await toggle.click()
    await eventually(() => row.getAttribute('data-task-calendar'), 'on')
    assert.deepEqual((await calls()).at(-1), ['POST', '/tasks/visit/calendar', { title: 'Machine service visit', due_date: '2026-12-25', due_time: '10:00' }])
    await hour('12').click()
    await eventually(() => page.evaluate(() => window.__calendar.at.time), '12:00')
    await eventually(() => detail.getByTestId('task-entry').count(), 0)      // "There: 10:00" stands until the calendar's answer is on the screen
    await toggle.click()
    await eventually(() => page.evaluate(() => window.__calendar.state), 'off')
    assert.deepEqual((await calls()).at(-1).slice(0, 2), ['DELETE', '/tasks/visit/calendar'])
    const count = (await calls()).length
    await page.evaluate(() => { window.__hold = new Promise(go => { window.__free = go }) })
    await toggle.click()
    await toggle.click({ delay: 0 })
    assert.equal(await toggle.getAttribute('aria-checked'), 'true')
    await page.evaluate(() => { window.__hold = null; window.__free() })
    await eventually(() => page.evaluate(() => window.__calendar.state), 'on')
    assert.equal((await calls()).length, count + 1)

    // it was not put in: the switch goes back and one word says so
    await show()
    await refuse('POST')
    await toggle.click()
    await row.getByText('Not added', { exact: true }).waitFor()
    assert.equal(await toggle.getAttribute('aria-checked'), 'false')

    // an entry that did not go along says where it stands, and leads there; without an answer only that it was not moved
    const linked = tasks.map(one => one.id === 'visit' ? { ...one, calendar: 'on' } : one)
    const stood = { state: 'on', at: { day: '2026-12-24', time: '13:00' } }
    await show({ tasks: linked, calendar: { ...stood, follow: { ...stood, state: 'not_done' } } })
    assert.equal(await toggle.getAttribute('aria-checked'), 'true')
    await hour('15').click()
    await detail.getByText('There: 13:00').waitFor()
    await day(26).click()
    await detail.getByText('There: Thu 24 Dec, 13:00').waitFor()
    await page.locator('[data-task-id="visit"] [data-task-behind]').waitFor()                // the week says it too
    for (const [follow, said] of [[{ state: 'not_done' }, 'Not moved'], [{ state: 'unknown' }, 'Not confirmed'], [{ state: 'held' }, 'Kalmex is paused'],
      [{ ...stood, at: { day: '2026-12-24', time: '15:00' }, state: 'not_done', name: 'Machine service visit' }, 'There: Machine service visit']]) {
      await show({ tasks: linked, calendar: { ...stood, follow } })
      await hour('15').click()
      await detail.getByText(said).waitFor()
      assert.equal(await toggle.getAttribute('aria-checked'), 'true')
    }
    // one that stayed behind while nobody looked is brought along when its window opens, once
    await show({ tasks: linked.map(one => one.id === 'visit' ? { ...one, calendar: 'behind' } : one), calendar: { ...stood, at: { day: '2026-12-23', time: '09:00' }, behind: true } })
    await eventually(async () => (await calls()).filter(([method, path]) => method === 'POST' && path === '/tasks/visit/calendar').length, 1)
    await eventually(() => page.evaluate(() => window.__calendar.at.time), '13:00')
    await eventually(() => page.locator('[data-task-behind]').count(), 0)

    // one the person made their own: opened, not changed; and one they changed: off is refused, and it is said
    await show({ tasks: linked, calendar: { ...stood, state: 'theirs' } })
    await detail.getByText('In your calendar', { exact: true }).waitFor()
    assert.equal(await toggle.count(), 0)
    assert.match(await detail.getByTestId('task-entry').getAttribute('href'), /^https:\/\/www\.google\.com\/calendar\//)
    await show({ tasks: linked, calendar: { ...stood, press: { ...stood, kept: true } } })
    await toggle.click()
    await detail.getByText('Changed there, stays').waitFor()
    assert.equal(await toggle.getAttribute('aria-checked'), 'true')

    // in an account that is not connected any more: it stays in Google, and a press starts anew
    await show({ tasks: linked, calendar: { state: 'left' } })
    await detail.getByText('Stays in Google').waitFor()
    assert.equal(await toggle.getAttribute('aria-checked'), 'false')
    await toggle.click()
    await eventually(() => toggle.getAttribute('aria-checked'), 'true')
    await show({ tasks: linked, calendar: { state: 'left', connect: true } })
    await detail.getByText('Stays in Google').waitFor()
    await toggle.click()
    assert.equal(await page.evaluate(() => window.went), 'connections visit')

    // two calendars of their own: which one is said, one press chooses the other, and the switch puts it there
    await show({ calendar: { account: 'home@example.test', accounts: ['home@example.test', 'work@example.test'] } })
    const account = detail.locator('[data-task-account]')
    assert.equal(await account.innerText(), 'home@example.test')
    await account.click()
    assert.equal(await account.innerText(), 'work@example.test')
    assert.equal(await toggle.getAttribute('aria-checked'), 'false', 'choosing is no yes')
    await toggle.click()
    await eventually(async () => (await calls()).at(-1)[2]?.account, 'work@example.test')
    await eventually(() => account.evaluate(el => el.tagName + ' ' + el.textContent), 'SPAN work@example.test')

    // still at Google: it is said, and looked at again until it has an end
    await show({ calendar: { press: { state: 'asked' } } })
    await page.evaluate(() => { window.__calendar.state = 'asked' })
    await toggle.click()
    await detail.getByText('Still being done').waitFor()
    await page.evaluate(() => Object.assign(window.__calendar, { state: 'on', at: { day: '2026-12-24', time: '13:00' } }))
    await eventually(() => detail.getByText('Still being done').count(), 0)
    assert.equal(await toggle.getAttribute('aria-checked'), 'true')
    await show()
    await page.evaluate(() => { window.__hold = new Promise(go => { window.__free = go }) })
    const started = Date.now()
    await toggle.click()
    await detail.getByText('Still being done').waitFor()
    assert.ok(Date.now() - started > 7000 && Date.now() - started < 12000, 'said after eight seconds')
    await page.evaluate(() => { window.__hold = null; window.__free() })
    await eventually(() => detail.getByText('Still being done').count(), 0)

    // deleting: the question says that the entry goes too
    await show({ tasks: linked, calendar: stood })
    await button('Delete').click()
    await detail.getByText('Delete, also in the calendar?').waitFor()
    assert.equal(await page.evaluate(() => document.activeElement.textContent), 'Keep')
    await page.keyboard.press('Escape')
    assert.equal(await detail.count(), 1, 'Escape keeps the task and the window')
    await button('Mark done').waitFor()
    await button('Delete').click()
    await button('Delete').click()
    await detail.waitFor({ state: 'detached' })
    assert.deepEqual((await calls()).at(-1), ['DELETE', '/tasks/visit', { confirm: true }])

    // no calendar: the press leads to Connections; a colleague has no switch at all
    await show({ calendar: { state: 'connect' } })
    assert.equal(await toggle.getAttribute('aria-checked'), 'false')
    await toggle.click()
    assert.equal(await page.evaluate(() => window.went), 'connections visit')
    assert.deepEqual((await calls()).filter(([, path]) => path.endsWith('/calendar') && path !== '/tasks/visit/calendar'), [])
    await show({ role: 'member' })
    assert.equal(await row.count(), 0)

    // the keyboard: it begins at the chosen day; the arrows walk and choose nothing; one Tab leads on
    await show()
    const at = () => page.evaluate(() => document.activeElement.dataset.day || document.activeElement.dataset.hourChoice || document.activeElement.textContent)
    await eventually(at, '2026-12-24')
    await page.keyboard.press('ArrowRight')
    await eventually(at, '2026-12-25')
    assert.deepEqual(await calls(), [])
    await page.keyboard.press('Enter')
    await eventually(() => pressed(day(25)), 'true')
    await page.keyboard.press('Tab')
    await eventually(at, '13')
    await page.keyboard.press('Home')
    await eventually(at, '08')
    // right to left the arrows go the way the eye goes
    await page.evaluate(() => { document.documentElement.dir = 'rtl' })
    await page.keyboard.press('ArrowLeft')
    await eventually(at, '09')
    assert.ok(await detail.evaluate(() => {
      const left = selector => document.querySelector(selector).getBoundingClientRect().left
      return left('[data-hour-choice="08"]') > left('[data-hour-choice="19"]') && left('.k-wfoot__away') > left('.k-wfoot__end') && left('.k-switchrow__label') > left('.k-switch')
    }))
    await page.evaluate(() => { document.documentElement.dir = 'ltr' })

    // a phone: everything in the width of the screen, a finger's height for each press; a long name in full lines
    await show({ calendar: { taken: { '2026-12-24': [9, 13] } } }, phone, 'offer')
    const sizes = await detail.evaluate(el => ({ over: el.scrollWidth > el.clientWidth + 1, page: document.documentElement.scrollWidth,
      low: [...el.querySelectorAll('button')].filter(one => !one.matches('.k-win__rename') && one.getBoundingClientRect().height < 43.5).map(one => one.className),
      cut: [...el.querySelectorAll('.k-day__name, .k-hour > bdi, .k-switchrow__label, .k-valueline__press')].filter(one => one.scrollWidth > one.clientWidth + 1).length }))
    assert.deepEqual(sizes, { over: false, page: phone.width, low: ['k-switch'], cut: 0 }, 'the switch is pressed on its whole row')
    assert.ok(await row.evaluate(el => el.getBoundingClientRect().height >= 44))
    await day(27).tap().catch(() => day(27).click())
    assert.equal(await pressed(day(27)), 'true')
  }
  assert.deepEqual(problems, [])
})

test('from a chat: Add to calendar opens the window of the task it made, and without a calendar Connections', { timeout: limit(120000) }, async () => {
  const problems = []
  const made = task('t1', 'Order sheets', 28, '10:00')
  const frames = [received(1, 'q1', 'Remind me to order sheets'),
    ev(2, 'receipt.recorded', 'q1', { receipt_id: 'r1', kind: 'record', summary: 'Order sheets, Monday 28 Dec.', told: { state: 'done', outcome: 'done', task_id: 't1', due_day: '2026-12-28' } }),
    ev(3, 'answer.committed', 'q1', { kind: 'result', text: 'Saved.', text_chars: 6, written_by: 'conversation', notes: [], links: [], outputs: [] })]
  for (const size of [computer, { ...phone, phone: true }]) {
    for await (const { page, show } of browserSession(size, problems)) {
      for (const calendar of ['off', 'connect']) {
        await show({ frames, setup: { places: true, task: made, calendar }, mark: { testid: 'chat2-task-calendar' } }, size)
        await page.evaluate(() => { window.__taskCalls = [] })
        await page.getByTestId('chat2-task-calendar').click()
        const detail = page.locator('[data-k-id="task-detail"]')
        await detail.waitFor()
        assert.equal((await page.evaluate(() => window.__taskCalls)).filter(([method]) => method !== 'GET').length, 0, 'nothing goes in before the press')
        const toggle = detail.getByRole('switch')
        assert.equal(await toggle.getAttribute('aria-checked'), 'false')
        await toggle.click()
        if (calendar === 'connect') {
          await page.waitForFunction(() => window.__places?.at(-1) === 'connections')
          await detail.waitFor({ state: 'detached' })
        } else {
          await page.waitForFunction(() => document.querySelector('[data-task-calendar="on"] [aria-checked="true"]'))
          assert.deepEqual((await page.evaluate(() => window.__taskCalls)).at(-1), ['POST', '/tasks/t1/calendar'])
        }
      }
    }
  }
  assert.deepEqual(problems, [])
})
