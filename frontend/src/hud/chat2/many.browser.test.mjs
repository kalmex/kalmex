import assert from 'node:assert/strict'
import test from 'node:test'
import { browserSession } from './exchangeBrowser.mjs'
import { ev, received, routing } from './eventFakes.mjs'
import { limit } from '../../testLimit.mjs'

const field = (label, value, choices = null) => ({ key: label.toLowerCase(), label, value, choices })
const cards = [
  ['send_email', 'Send the estimate', [field('From', 'info@example.org', ['info@example.org', 'sales@example.org']),
    field('To', 'buyer@example.org'), field('Message', 'The revised estimate is ready for review.')], 'waiting', ['buyer@example.org']],
  ['create_task', 'Order paper', [field('Due', 'Friday')]],
  ['add_calendar_block', 'Reserve the studio', [field('Time', '10:00', ['10:00', '12:00'])]],
  ['remember', 'Save a preference', [field('Paper', 'Matte')]],
  ['create_task', 'Schedule pickup', [field('Due', 'Monday')], 'failed'],
  ['save_draft', 'Save the receipt', [field('Folder', 'Drafts')]],
]
function scenario() {
  const frames = [received(1, 'q1', 'Send the estimate, arrange supplies and pickup, reserve the studio and save the receipt.')]
  for (const [i, [tool, title, fields, state = 'waiting', outside = []]] of cards.entries()) {
    const data = { action_id: 'a' + i, tool, title, fields, state: 'waiting', outside, result: null }
    frames.push({ ...frames[0], seq: frames.length + 1, type: 'action.opened', data })
    // a card opens waiting; how it went comes after
    if (state === 'failed') {
      frames.push({ ...frames[0], seq: frames.length + 1, type: 'action.changed',
        data: { ...data, state, result: { text: 'Calendar unavailable. Nothing was scheduled.', link: null } } })
    }
  }
  frames.push(ev(9, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }))
  const answer = ev(10, 'answer.committed', 'q1', { kind: 'answer', text: 'Here are the details for review.' })
  answer.data.form = { title: 'Delivery', fields: [
    { key: 'size', label: 'Which parcel size should I use?', options: ['Small', 'Large'], free: true },
  ] }
  frames.push(answer)
  frames.push(ev(11, 'request.state', 'q1', { state: 'answered' }))
  return frames
}

test('independent approvals, corrected sender, retry and one question', { timeout: limit(120000) }, async ({ signal }) => {
  const errors = []
  for await (const { page } of browserSession({ width: 1280, height: 900 }, errors, { signal })) {
    page.setDefaultTimeout(6000)
    page.on('pageerror', e => console.error(e.message))
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 })
      await page.evaluate(frames => {
        window.__posts = []
        window.__show({ frames, phone: innerWidth === 390, setup: { many: true, liveFrames: true, replyOnSend: 'Recorded.' } })
      }, scenario())
      const id = name => page.getByTestId('chat2-' + name)
      const button = (root, name) => root.getByRole('button', { name, exact: true })
      const card = i => page.getByRole('group', { name: cards[i][1], exact: true })
      const shot = async (name, target) => {
        if (!process.env.N2_SHOTS) return
        await target.evaluate(el => el.scrollIntoView({ block: 'center' }))
        await page.waitForTimeout(550)
        await page.screenshot({ path: process.env.N2_SHOTS + '/' + width + '-' + name + '.png' })
      }
      await id('count').waitFor()
      const record = key => page.locator(`[data-record="${key}"]`)
      const sheet = async () => { if (width === 390) await page.locator('[data-cb-bar]').click() }
      const back = async () => { if (width === 390 && await page.locator('.cb-sheet').count()) await page.keyboard.press('Escape') }
      const head = page.locator('.cb-head, .cb-foot')          // Approve all: in the sheet's heading, under the cards beside the chat
      // Only waiting cards are in the block. The question and the failed record stay in the exchange.
      assert.equal(await page.locator('[data-hud="transcript"] .cb-card').count(), 0)
      assert.match(await id('count').innerText(), /6 requests/)
      await id('count').click()
      assert.equal(await id('action').count(), 5)
      assert.equal(await page.locator('[data-record]').count(), 6)
      assert.equal(await card(0).locator('[data-cb-more]').getAttribute('aria-expanded'), 'true', 'its words came from elsewhere: open from the start')
      await button(card(0), 'From: info@example.org').press('Enter')
      await page.locator('[data-row="sales@example.org"]').press('Enter')
      await card(0).getByText('sales@example.org').waitFor()
      await shot('sender', card(0))
      await head.getByRole('button', { name: /Approve all/ }).click()
      await page.locator('[data-action-id="a3"][data-state="done"]').waitFor()
      assert.deepEqual(await page.evaluate(() => window.__posts.map(p => p.path.split('/')[4])), ['a0', 'a1', 'a2', 'a3'])
      await button(card(0), 'Approve').press('Enter')
      await record('a0').getByRole('link').waitFor()
      assert.equal(await record('a0').getByRole('link').getAttribute('target'), '_blank')
      await button(card(5), 'Reject').click()
      await back()
      await shot('retry', record('a4'))
      await button(record('a4'), 'Try again').press('Enter')
      await record('a4').getByRole('link').waitFor()
      await id('ask-other').click()
      await id('ask-input').fill('Medium')
      const small = button(page.getByRole('group', { name: 'Which parcel size should I use?' }), 'Small')
      await small.press('Space')
      assert.equal(await small.getAttribute('aria-pressed'), 'true')
      await shot('choice', id('ask-fields'))
      await id('ask-send').press('Enter')
      await page.getByText('Recorded.', { exact: true }).first().waitFor()
      const posts = await page.evaluate(() => window.__posts)
      assert.deepEqual(posts[0].body, { key: 'from', value: 'sales@example.org' })
      assert.match(posts.at(-1).body.message, /Small/)
      assert.doesNotMatch(posts.at(-1).body.message, /Medium/)
      assert.match(await id('count').innerText(), /5 approved, 1 rejected/)
      await shot('results', id('count'))

      const text = 'Your order will be ready on Friday.'
      const draft = ev(3, 'answer.committed', 'q2', { kind: 'answer', text: 'Here is the mail.',
        notes: [{ key: 'mail.draft', draft_id: 'd1', from: 'info@example.org', to: 'buyer@example.org', subject: 'Pickup', text, files: [] }] })
      const uncertain = { ...scenario()[1], type: 'action.changed', request_id: 'q2', data: { ...scenario()[1].data,
        state: 'unsure', result: { text: 'Check Sent mail before sending again.', link: null } } }
      const frames = [received(1, 'q2', 'Draft a pickup reminder and check my estimate.'), uncertain, draft,
        ev(4, 'request.state', 'q2', { state: 'answered' }),
        received(5, 'q3', 'Find the delivery schedule.'),
        ev(6, 'request.state', 'q3', { state: 'failed', failure: { plain_key: 'failed' } })]
      await page.evaluate(frames => {
        window.__posts = []
        window.__show({ frames, phone: innerWidth === 390, setup: { many: true, liveFrames: true, replyOnSend: 'Received.' } })
      }, frames)
      await id('count').click()
      await record('a0').getByText('Check Sent mail before sending again.').waitFor()
      assert.equal(await record('a0').getByRole('button', { name: 'Try again' }).count(), 0)
      await id('draft').getByRole('button').click()
      await page.getByRole('textbox', { name: 'Draft text' }).fill('Pickup is now on Monday.')
      await shot('draft', id('mail'))
      await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
      await id('draft-copy').click()
      assert.equal(await page.evaluate(() => navigator.clipboard.readText()), 'Pickup is now on Monday.')
      assert.equal(await card(0).getByRole('button').count(), 0)
      await id('draft-save').press('Enter')
      await id('mail').waitFor({ state: 'detached' })
      await id('draft').getByRole('button').click()
      await page.getByRole('textbox', { name: 'Draft text' }).fill('Pickup is now on Monday.')
      await id('draft-send').press('Enter')
      await id('mail').waitFor({ state: 'detached' })
      await button(id('failed'), 'Try again').press('Enter')
      await page.getByText('Received.', { exact: true }).waitFor()
      const sent = await page.evaluate(() => window.__posts)
      // a press under a draft asks for its card with the text as it stands here; no message goes through the chat
      assert.ok(sent.slice(0, 2).every(p => p.path.endsWith('/drafts/d1/ask')))
      assert.deepEqual(sent.slice(0, 2).map(p => p.body), ['save', 'send'].map(what => (
        { request_id: 'q2', do: what, text: 'Pickup is now on Monday.' })))
      assert.equal(sent[2].body.origin, 'retry')

      // one card alone: no bulk button; the standing yes is offered once, says what it covers, and what ran can be taken back
      const one = (n, state, more = {}) => ({ ...scenario()[2], request_id: 'q4', seq: n, type: state === 'waiting' ? 'action.opened' : 'action.changed',
        data: { ...scenario()[2].data, action_id: 'b' + n, seen: 'mark-b' + n, always: true, state, ...more } })
      await page.evaluate(frames => {
        window.__posts = []
        window.__show({ frames, phone: innerWidth === 390, setup: { many: true, liveFrames: true } })
      }, [received(1, 'q4', 'Order paper and call the printer.'), one(2, 'waiting'),
        one(3, 'done', { title: 'Call the printer', by_itself: true, undo: true, result: { text: 'Added.', link: null } })])
      const alone = page.locator('[data-action-id="b2"]')
      const ran = record('b3')
      await id('count').click()
      await alone.locator('[data-cb-more]').click()
      assert.equal(await page.getByRole('button', { name: /Approve all/ }).count(), 0)
      assert.equal(await page.getByRole('button', { name: /Reject all/ }).count(), 0)
      assert.equal(await id('always').count(), 1)
      assert.match(await alone.innerText(), /only from your own words/)
      assert.match(await ran.innerText(), /Done without asking/)
      await shot('always', alone)
      await back()
      await ran.getByTestId('chat2-undo').press('Enter')
      await ran.getByText('Taken back').waitFor()
      assert.equal(await ran.getByTestId('chat2-undo').count(), 0)
      if (width === 390) { await sheet(); await alone.locator('[data-cb-more]').click() }
      await id('always').press('Enter')
      await alone.getByText('From now on without asking.').waitFor()
      assert.deepEqual(await page.evaluate(() => window.__posts.map(p => [p.path.split('/').slice(4).join('/'), p.body])),
        [['b3/undo', {}], ['b2/decide', { decision: 'approve', always: true, seen: 'mark-b2' }]])

      // a part Kalmex chose itself: another of its choices, or the person's own words; task changes count into Approve all,
      // which names what it covers; Reject all closes everything that waits
      const block = { action_id: 'k1', tool: 'add_calendar_block', title: 'Block time in the calendar', seen: 'x', outside: [], state: 'waiting', result: null,
        fields: [{ ...field('What', 'Unavailable', ['Unavailable', 'Focus time']), key: 'title', free: true }, field('When', 'Friday 25 Dec, 13:00 - 14:00'),
          field('Calendar', 'info@example.org', ['info@example.org', 'team@example.org'])] }
      const gone = n => ({ ...block, action_id: 'k' + n, tool: 'update_task', title: 'Change a task', fields: [{ ...field('Task', 'Old task ' + n), key: 'task' }] })
      const letterOut = { ...block, action_id: 'k4', tool: 'send_draft', title: 'Send an email', fields: [field('To', 'buyer@example.org')] }
      const at = (seq, data) => ({ ...scenario()[1], request_id: 'q6', seq, data })
      await page.evaluate(frames => {
        window.__posts = []
        window.__show({ frames, phone: innerWidth === 390, setup: { many: true, liveFrames: true } })
      }, [received(1, 'q6', 'Block my schedule and clear my tasks.'), at(2, block), at(3, gone(2)), at(4, gone(3)), at(5, letterOut)])
      const chosen = page.locator('[data-action-id="k1"]')
      await sheet()
      await chosen.locator('[data-cb-more]').click()
      await page.getByText('Approve all covers: Block time in the calendar: Unavailable; Change a task: Old task 2; Change a task: Old task 3').waitFor()
      await head.getByRole('button', { name: 'Approve all (3)' }).waitFor()
      await shot('correct', chosen)
      await button(chosen, 'Edit: What').press('Enter')
      await chosen.getByRole('textbox', { name: 'What' }).fill('Dentist')
      assert.ok(await button(chosen, 'Approve').isDisabled() && await head.getByRole('button', { name: 'Approve all (3)' }).isDisabled())
      await shot('correct-own', chosen)
      await chosen.getByRole('textbox', { name: 'What' }).press('Enter')
      await button(chosen, 'What: Dentist').waitFor()
      await button(chosen, 'Calendar: info@example.org').press('Enter')
      await page.locator('[data-row="team@example.org"]').press('Enter')
      await button(chosen, 'Calendar: team@example.org').waitFor()
      await page.getByRole('button', { name: 'Reject all (4)' }).press('Enter')
      await page.locator('[data-action-id="k4"][data-state="rejected"]').waitFor()
      assert.deepEqual(await page.evaluate(() => window.__posts.map(p => [p.path.split('/')[4], p.body.value || p.body.decision])),
        [['k1', 'Dentist'], ['k1', 'team@example.org'], ['k1', 'reject'], ['k2', 'reject'], ['k3', 'reject'], ['k4', 'reject']])

      // what ended says in a line what happened, with its details one press away; its mail says the same and offers only
      // what still does something
      const letter = { action_id: 'm1', tool: 'send_draft', title: 'Send an email', seen: 'x', draft: 'd1', outside: [], state: 'waiting', result: null,
        fields: [field('From', 'info@example.org'), field('To', 'buyer@example.org'), field('Subject', 'Pickup'), field('Text', text)] }
      const happened = { text: 'Sent at 10:06 from info@example.org to buyer@example.org.', link: 'https://mail.google.com/mail/?authuser=info#all/18f' }
      const saved = { ...letter, action_id: 'm2', draft: 'd2', tool: 'save_draft', title: 'Save a draft in Gmail', state: 'done',
        result: { text: 'Saved at 10:05 in the Gmail drafts of info@example.org.', link: null } }
      const kept = ev(5, 'answer.committed', 'q5', { kind: 'answer', text: 'Review the mail before sending.', notes: ['d1', 'd2'].map(draft_id => (
        { key: 'mail.draft', draft_id, from: 'info@example.org', to: 'buyer@example.org', subject: 'Pickup', text, files: [] })) })
      const on = (seq, type, data) => ({ ...scenario()[1], request_id: 'q5', seq, type, data })
      await page.evaluate(frames => window.__show({ frames, phone: innerWidth === 390, setup: { many: true, liveFrames: true } }),
        [received(1, 'q5', 'Send it, and keep the other one.'), on(2, 'action.opened', letter), on(3, 'action.opened', { ...saved, state: 'waiting', result: null }),
          on(4, 'action.changed', saved), kept, ev(6, 'request.state', 'q5', { state: 'answered' })])
      await id('count').click()
      const went = record('m1')
      await page.locator('[data-action-id="m1"] [data-cb-open]').click()
      assert.equal(await id('draft').count(), 0)
      await id('draft-send').waitFor()
      await shot('draft-open', id('mail'))
      await page.evaluate(frames => window.__pushChatFrames(frames), [on(7, 'action.changed', { ...letter, state: 'done', result: happened })])
      await id('mail').waitFor({ state: 'detached' })
      assert.equal(await id('draft-send').count(), 0)
      assert.equal(await went.getByRole('link', { name: /Open: Send an email/ }).getAttribute('href'), happened.link)
      await went.getByTestId('chat2-details').press('Enter')
      await went.getByText(happened.text).waitFor()
      await went.getByText(text, { exact: true }).waitFor()
      await shot('ended-details', went)
      await button(went, 'Read mail').click()
      await id('draft-copy').waitFor()
      assert.equal(await id('draft-send').count(), 0)
      assert.equal(await id('draft-save').count(), 0)
      assert.ok(await id('mail').locator('textarea').evaluate(el => el.readOnly))
      await page.keyboard.press('Escape')
      await button(record('m2'), 'Read mail').click()
      await id('draft-send').waitFor()
      assert.equal(await id('draft-save').count(), 0)
      await id('draft-copy').waitFor()
      await page.keyboard.press('Escape')
      await record('m2').getByTestId('chat2-details').press('Enter')
      await record('m2').getByText('Saved at 10:05').waitFor()

      await page.evaluate(frames => window.__show({ frames, phone: innerWidth === 390, setup: { many: true } }),
        [received(1, 'q5', 'Review both mails.'), on(2, 'action.opened', letter),
          on(3, 'action.opened', { ...saved, state: 'waiting', result: null }), kept])
      await id('count').click()
      await page.getByRole('button', { name: 'Reject all (2)' }).waitFor()
      assert.equal(await page.getByRole('button', { name: /Approve all/ }).count(), 0)

      const other = scenario()
      other[0].data.author_id = 'other-person'
      await page.evaluate(frames => window.__show({ frames, phone: innerWidth === 390, setup: { many: true } }), other)
      await id('count').waitFor()
      await id('count').click()
      assert.equal(await id('action').count(), 0)
      assert.equal(await id('ask-send').count(), 0)
      assert.equal(await page.locator('[data-record] button:not([data-cb-name])').count(), 0)
      assert.equal(await page.getByRole('button', { name: /Approve all/ }).count(), 0)
      assert.equal(await id('ask-send').count(), 0)
    }
  }
  assert.deepEqual(errors, [])
})

// The same two readers see the same decisions, even if one of them is in
// the middle of editing. The server stream, never the POST, owns the order.
test('nine cards, focus, replay, long mail and a replacement in a second window', { timeout: limit(120000) }, async ({ signal }) => {
  const errors = []
  const size = { width: 1366, height: 768 }
  for await (const { page } of browserSession(size, errors, { signal })) {
    const make = place => ({ action_id: 't' + place, place, tool: 'create_task', title: 'Add a task', state: 'waiting',
      fields: [field('Title', place === 7 ? 'long'.repeat(100) : 'Task ' + place), field('Due', 'Friday')],
      seen: 'v' + place, always: true, outside: [], result: null })
    const frames = [received(1, 'q1', 'Plan the work.'), ...[2, 0, 1, 4, 3, 6, 5, 8, 7].map((n, i) =>
      ev(i + 2, 'action.opened', 'q1', make(n))), ev(11, 'answer.committed', 'q1', { kind: 'answer', text: 'Ready for review.' })]
    const open = async (tab, list) => {
      await tab.waitForFunction(() => !!window.__show)
      await tab.evaluate(frames => window.__show({ frames, setup: { liveFrames: true, many: true } }), list)
      await tab.getByTestId('chat2-count').waitFor()
    }
    const change = (tab, frame) => tab.evaluate(frame => window.__pushChatFrames([frame]), frame)
    const second = await page.context().newPage()
    await second.goto(page.url())
    await open(second, frames)
    await open(page, frames)
    await page.bringToFront()
    const cards = page.locator('.cb-card')
    assert.deepEqual(await cards.evaluateAll(els => els.map(el => el.dataset.actionId)), Array.from({ length: 9 }, (_, i) => 't' + i))
    assert.equal(await page.locator('.cb-card [data-first]').count(), 1)
    await cards.last().scrollIntoViewIfNeeded()
    assert.ok(await page.locator('.cb-cards').evaluate(el => el.scrollTop > 0 && el.scrollWidth === el.clientWidth))
    const count = page.getByTestId('chat2-count')
    await count.focus()
    await page.keyboard.press('Tab')
    await page.waitForFunction(() => document.activeElement.closest('.cb-block'))
    const y = async () => Math.round((await page.getByTestId('chat2-message').boundingBox()).y)
    const before = await y()
    const done = ev(12, 'action.changed', 'q1', { ...make(0), state: 'done', undo: true, result: { text: 'Added.', task_id: 'task-1' } })
    await cards.first().getByRole('button', { name: 'Approve', exact: true }).press('Enter')
    await page.waitForFunction(() => document.activeElement.closest('[data-action-id="t1"]'))
    assert.equal(await y(), before)
    await change(second, done)
    await second.getByText('9 requests: 1 approved, 8 wait').waitFor()
    await second.reload()
    await open(second, [...frames, done])
    assert.equal(await second.locator('.cb-card').count(), 8)
    await second.getByTestId('chat2-count').click()
    await second.getByTestId('chat2-undo').waitFor()
    await page.locator('.cb-card[data-action-id="t0"]').waitFor({ state: 'detached' })
    assert.equal(await y(), before)
    const text = 'First line\n' + 'A very long message.\n'.repeat(150) + 'Last line'
    const letter = { action_id: 'mail', tool: 'send_draft', title: 'Send an email', draft: 'd1', seen: 'first', always: false, state: 'waiting',
      fields: [field('To', 'buyer@example.org'), field('From', 'help@example.org'), field('Subject', 'Pickup'), field('Text', text)],
      outside: [], result: null }
    const sent = ev(13, 'action.opened', 'q1', letter)
    await change(second, sent)
    await page.setViewportSize({ width: 959, height: 768 })
    await page.locator('[data-cb-bar]').click()
    await page.locator('.cb-sheet').waitFor()
    await page.keyboard.press('Escape')
    await page.locator('[data-cb-bar]:focus').waitFor()
    await second.bringToFront()
    await second.locator('.cb-card[data-action-id="mail"]').getByRole('button', { name: 'Edit', exact: true }).click()
    const box = second.getByRole('textbox', { name: 'Draft text' })
    assert.equal(await box.inputValue(), text)
    await box.fill('New version.')
    await second.getByTestId('chat2-draft-send').click()
    await second.waitForFunction(() => window.__posts?.length)
    const presses = await second.evaluate(() => window.__posts)
    assert.deepEqual(presses.map(p => p.body), [{ request_id: 'q1', do: 'send', text: 'New version.' }])
    const next = { ...letter, action_id: 'mail2', seen: 'second', fields: [...letter.fields.slice(0, 3), field('Text', 'New version.')] }
    await change(second, ev(14, 'action.opened', 'q1', next))
    await change(second, ev(15, 'action.changed', 'q1', { ...letter, state: 'rejected', replaced: true }))
    await second.locator('[data-record="mail"]').getByText('Replaced').waitFor()
    await second.locator('[data-action-id="mail2"] [data-cb-open]').click()
    assert.equal(await box.inputValue(), 'New version.')
    await second.getByTestId('chat2-draft-send').click()
    await second.waitForFunction(() => window.__posts.length === 2)
    assert.deepEqual(await second.evaluate(() => window.__posts.at(-1).body), { decision: 'approve', seen: 'second' })
    await second.close()
  }
  assert.deepEqual(errors, [])
})

test('a written mail stands as a card beside the chat, opens in it and can be put away', { timeout: limit(60000) }, async ({ signal }) => {
  const note = (id, to, subject, text) => [{ key: 'mail.draft', draft_id: id, from: 'info@example.org', to, subject, text, files: [] }]
  const frames = [received(1, 'q1', 'Write to the buyer'), ev(2, 'answer.committed', 'q1', { kind: 'answer', text: 'I wrote it.', notes: note('d1', 'buyer@example.org', 'Pickup', 'Ready on Friday.') }),
    ev(3, 'request.state', 'q1', { state: 'answered' }), received(4, 'q2', 'And one in Hebrew'),
    ev(5, 'answer.committed', 'q2', { kind: 'answer', text: 'I wrote it in Hebrew.', notes: note('d2', 'dana@example.org', 'מה שלומך?', 'היי דנה,\nיום טוב!') }), ev(6, 'request.state', 'q2', { state: 'answered' })]
  const errors = []
  for await (const { page } of browserSession({ width: 1366, height: 900 }, errors, { signal })) {
    page.setDefaultTimeout(6000)
    await page.evaluate(f => window.__show({ frames: f, phone: false, setup: { many: true, liveFrames: true, replyOnSend: 'x' } }), frames)
    const cards = page.getByTestId('chat2-mail-card')
    await cards.nth(1).waitFor()
    assert.equal(await cards.count(), 2)
    await cards.nth(1).getByRole('button', { name: 'Edit', exact: true }).click()
    const box = page.getByRole('textbox', { name: 'Draft text' })
    await box.waitFor()
    assert.equal(await box.evaluate(el => getComputedStyle(el).direction), 'rtl', 'Hebrew stands at the right in its field')
    await page.keyboard.press('Escape')
    await cards.first().getByRole('button', { name: 'Not now', exact: true }).click()
    await cards.nth(1).waitFor({ state: 'detached' })
    assert.equal(await cards.count(), 1)
    assert.equal(await page.getByTestId('chat2-draft').count(), 2, 'the links under the answers stay')
  }
  assert.deepEqual(errors, [])
})

test('what may be there already says so before its yes, and one that went out asks for none', { timeout: limit(60000) }, async ({ signal }) => {
  const errors = []
  for await (const { page } of browserSession({ width: 1280, height: 900 }, errors, { signal })) {
    page.setDefaultTimeout(6000)
    const show = (frames, setup = {}) => page.evaluate(a => { window.__posts = []; window.__show(a) }, { frames, setup: { many: true, liveFrames: true, ...setup } })
    const check = { ...field('Check', 'The first try of this was not confirmed.'), key: 'earlier' }
    const block = { action_id: 'k1', tool: 'add_calendar_block', title: 'Block time in the calendar', seen: 'x', always: false, outside: [], state: 'waiting', result: null,
      fields: [check, field('Title', 'Visit'), field('When', 'Friday 25 Dec, 13:00 - 14:00')] }
    const task = n => ({ ...block, action_id: 't' + n, tool: 'create_task', title: 'Add a task', fields: [field('Title', 'Task ' + n)] })
    const letter = { ...block, action_id: 'm1', tool: 'send_draft', title: 'Send an email', draft: 'd1',
      fields: [check, field('From', 'info@example.org'), field('To', 'buyer@example.org'), field('Subject', 'Pickup'), field('Text', 'Ready on Friday.')] }
    await show([received(1, 'q1', 'Put it in again.'), ...[block, task(1), task(2), letter].map((a, i) => ev(i + 2, 'action.opened', 'q1', a))])
    await page.getByTestId('chat2-count').click()
    await page.locator('[data-action-id="k1"]').getByText(check.value).waitFor()
    await page.getByRole('button', { name: 'Approve all (2)' }).first().waitFor()
    await page.locator('[data-action-id="m1"] [data-cb-open]').click()
    await page.getByTestId('chat2-mail').getByText(check.value).waitFor()
    assert.equal(await page.getByTestId('chat2-mail').locator('.cb-host').getByText(check.value).count(), 0)
    const went = 'This mail went out with the first yes. Nothing was sent now.'
    await show([received(1, 'q1', 'Write to the buyer'), ev(2, 'answer.committed', 'q1', { kind: 'answer', text: 'I wrote it.', notes: [
      { key: 'mail.draft', draft_id: 'd1', from: 'info@example.org', to: 'buyer@example.org', subject: 'Pickup', text: 'Ready on Friday.', files: [] }] }), ev(3, 'request.state', 'q1', { state: 'answered' })], { wentOut: went })
    await page.locator('[data-action-id="d1"] [data-cb-open]').click()
    await page.getByTestId('chat2-draft-send').click()
    await page.getByTestId('chat2-mail').getByRole('alert').getByText(went).waitFor()
  }
  assert.deepEqual(errors, [])
})
