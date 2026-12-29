// "[Client name]" in a text is the business's own list of customers (owner, 27 Dec 2026: "should be a list of them i can open and choose
// the one, then save the PDF with its name"), in an answer and on a draft that goes to nobody yet, on a computer and a phone.
import assert from 'node:assert/strict'
import test from 'node:test'
import { browserSession } from './exchangeBrowser.mjs'
import { ev, received, routing } from './eventFakes.mjs'
import { limit } from '../../testLimit.mjs'

const customers = [{ id: 'c1', name: 'Dana Cohen', company: 'Cohen Ltd', email: 'dana@example.org' }, { id: 'c2', name: 'Noa Levi', company: '', email: '' }]
const people = [{ name: 'Tal Stone', email: 'tal@mail.example' }, { name: 'Dana', email: 'dana@example.org' }, { name: '', email: 'info@shop.example' }]
const offer = 'Here is an offer you can send to your clients:\n\n**Subject:** 50% off all services\n\nHi [Client Name],\n\nWe are offering 50% off. Thank you, [Client Name]!'
const letter = 'Hi [Client name],\n\nWe are offering 50% off all our services.'
const frames = [received(1, 'q1', 'wrtie an offer to my cliens'), ev(2, 'request.outcome', 'q1', { outcome: 'answer', routing: routing() }), ev(3, 'answer.committed', 'q1', { kind: 'answer', text: offer }),
  ev(4, 'request.state', 'q1', { state: 'answered' }), received(5, 'q2', 'as a mail'),
  ev(6, 'answer.committed', 'q2', { kind: 'answer', text: 'The draft is ready.', notes: [{ key: 'mail.draft', draft_id: 'd1', from: 'info@example.org', to: '', subject: 'An offer for [Client name]', text: letter, files: [] }] }),
  ev(7, 'request.state', 'q2', { state: 'answered' })]

// two points of a control as they stand on the screen: one pixel inside its corner, and the middle of its upper edge
async function cornerAndTop(page, control) {
  const box = await control.boundingBox()
  const picture = (await page.screenshot({ clip: { x: Math.round(box.x), y: Math.round(box.y), width: Math.round(box.width), height: Math.round(box.height) } })).toString('base64')
  return page.evaluate(async src => {
    const image = new Image(); image.src = 'data:image/png;base64,' + src; await image.decode()
    const canvas = document.createElement('canvas'); canvas.width = image.width; canvas.height = image.height
    const ink = canvas.getContext('2d'); ink.drawImage(image, 0, 0)
    return [[1, 1], [Math.round(image.width / 2), 4]].map(([x, y]) => [...ink.getImageData(x, y, 1, 1).data].slice(0, 3))
  }, picture)
}

for (const [width, height] of [[1366, 900], [390, 844]]) {
  test(`a customer is chosen in the text and the file carries the name, at ${width}`, { timeout: limit(90000) }, async ({ signal }) => {
    const errors = [], phone = width === 390
    for await (const { page } of browserSession({ width, height }, errors, { signal })) {
      page.setDefaultTimeout(8000)
      const show = more => page.evaluate(a => { window.__posts = []; window.__show(a) }, { frames, phone, setup: { many: true, liveFrames: true, replyOnSend: 'x', ...more } })
      const shot = async name => { if (process.env.KALMEX_SHOTS) { await page.waitForTimeout(300); await page.screenshot({ path: `${process.env.KALMEX_SHOTS}/client-${width}-${name}.png` }) } }
      await show({ customers, people })
      const answer = page.locator('[data-request-id="q1"]').getByTestId('chat2-answer-text').first()
      const picks = answer.getByTestId('client-pick')
      await picks.first().waitFor()
      assert.deepEqual((await picks.allInnerTexts()).map(x => x.replace(/\u2060/g, '')), ['Choose a name', 'Choose a name'])
      await picks.first().click()
      const list = page.getByTestId('box-list')
      await list.getByText('Noa Levi').waitFor()
      await shot('list')
      await list.getByText('Tal Stone').waitFor()
      assert.equal(await list.locator('[data-row]').count(), 3, 'each person once, none without a name')
      const box = await list.boundingBox()
      assert.ok(box.x >= 0 && box.x + box.width <= width && box.y >= 0 && box.y + box.height <= height, JSON.stringify(box))
      await list.getByRole('button', { name: /Dana Cohen/ }).click()
      await list.waitFor({ state: 'detached' })
      assert.match(await answer.innerText(), /Hi Dana Cohen[\s\u2060]*,[\s\S]*Thank you, Dana Cohen[\s\u2060]*!/)
      await shot('chosen')
      // copied and saved as it stands there
      await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
      const q1 = page.locator('[data-k-exchange][data-request-id="q1"]')
      await q1.getByTestId('chat2-copy').click()
      assert.match(await page.evaluate(() => navigator.clipboard.readText()), /Hi Dana Cohen,/)
      const save = async (press, format = 'pdf') => {
        await press.click()
        const [file] = await Promise.all([page.waitForEvent('download'), page.getByTestId('chat2-share-' + format).click()])
        return file.suggestedFilename()
      }
      assert.equal(await save(q1.getByTestId('chat2-share')), '50 off all services - Dana Cohen.pdf')
      // another one after it
      await picks.first().click()
      await list.getByRole('button', { name: /Noa Levi/ }).click()
      assert.match(await answer.innerText(), /Hi Noa Levi/)
      // a name nobody knows yet, typed
      await picks.first().click()
      await list.getByRole('searchbox').fill('Mr Green')
      await list.getByRole('button', { name: 'Use Mr Green' }).click()
      assert.match(await answer.innerText(), /Hi Mr Green/)

      // the draft goes to nobody yet: the same list, the address with it, the name in its words
      if (phone) await page.getByTestId('chat2-draft').getByRole('button').click()
      else await page.getByTestId('chat2-mail-card').getByRole('button', { name: 'Edit', exact: true }).click()
      const mail = page.getByTestId('chat2-mail'), words = page.getByRole('textbox', { name: 'Draft text' })
      await words.waitFor()
      const send = mail.getByTestId('chat2-draft-send'), to = mail.getByTestId('client-box-mail').getByRole('combobox'), name = mail.getByTestId('client-box').getByRole('combobox')
      assert.deepEqual(await mail.locator('dt').allInnerTexts(), ['From', 'To', 'Name'])
      // one box, and somebody likely stands in it already: with the name in the words, and nothing opened by itself
      await page.waitForFunction(() => document.querySelector('[data-testid="client-box-mail"] input').value === 'dana@example.org')
      assert.equal(await name.inputValue(), 'Dana Cohen')
      assert.match(await words.inputValue(), /^Hi Dana Cohen,/)
      assert.equal(await list.count(), 0)
      await shot('suggested')
      // a click opens the others under it, whole at once: nothing loads into it, and it keeps its place
      await to.click()
      await list.waitFor()
      const first = await list.boundingBox()
      assert.equal(await list.locator('[data-row]').count(), 3, 'only who has an address: a customer, two from the mail')
      assert.equal(await list.getByRole('searchbox').count() + await list.getByRole('textbox').count(), 0, 'one text box, the one in the row')
      assert.equal(await list.getByText('Add').count(), 0)
      const field = await mail.getByTestId('client-box-mail').boundingBox()
      assert.ok(first.y >= field.y + field.height - 1 || first.y + first.height <= field.y + 1, 'the list never covers its box')
      await shot('addresses')
      await page.waitForTimeout(500)
      assert.deepEqual(await list.boundingBox(), first)
      // typed in the same box: an address nobody knows, whose name is open again
      await to.fill('levi@new.example')
      assert.equal(await words.inputValue(), letter, 'an address is no name')
      assert.ok(await send.isDisabled(), 'nobody gets a mail that still says [Client name]')
      await to.fill('levi@new')
      await name.click()
      assert.equal(await to.inputValue(), 'levi@new', 'half an address stays to be finished')
      await list.getByRole('button', { name: /Noa Levi/ }).click()
      assert.ok(await send.isDisabled(), 'half an address is none')
      await to.fill('levi@new.example')
      await to.press('Enter')
      await list.waitFor({ state: 'detached' })
      assert.equal(await name.inputValue(), 'Noa Levi')
      assert.ok(await send.isEnabled())
      // the button that can be pressed now is painted with its round corners: a corner shows the card behind it, not the button's gold
      await page.waitForTimeout(700)
      const [corner, gold] = await cornerAndTop(page, send)
      assert.ok(corner[0] < gold[0] - 60, `the corner ${corner} is as gold as the button ${gold}`)
      await words.fill((await words.inputValue()) + '\nSee you, Noa Levi.')
      // the arrow keys go into the list, Enter chooses; the first that fits is chosen with Enter too
      await to.click()
      await to.press('ArrowDown')
      await page.keyboard.press('Enter')
      await list.waitFor({ state: 'detached' })
      assert.equal(await to.inputValue(), 'dana@example.org')
      await to.fill('tal')
      await to.press('Enter')
      assert.equal(await to.inputValue(), 'tal@mail.example')
      await to.click()
      await page.keyboard.press('Escape')
      await list.waitFor({ state: 'detached' })
      assert.equal(await mail.count(), 1, 'Escape closes the list, not the mail')
      await to.click()
      await list.getByRole('button', { name: /Dana Cohen/ }).click()
      assert.equal(await words.inputValue(), 'Hi Dana Cohen,\n\nWe are offering 50% off all our services.\nSee you, Dana Cohen.')
      assert.equal(await to.inputValue(), 'dana@example.org')
      await shot('draft')
      assert.equal(await save(mail.getByTestId('chat2-draft-share')), 'An offer for Dana Cohen.pdf')
      await send.click()
      await mail.waitFor({ state: 'detached' })
      assert.equal(await page.evaluate(() => window.__posts.filter(p => p.path.endsWith('/ask')).at(-1).body.do), 'send', 'nothing is kept behind what goes out')
      assert.deepEqual(await page.evaluate(() => window.__posts.filter(p => p.path.endsWith('/ask') && p.body.do !== 'keep').map(p => p.body)), [{ request_id: 'q2', do: 'send',
        text: 'Hi Dana Cohen,\n\nWe are offering 50% off all our services.\nSee you, Dana Cohen.', to: 'dana@example.org', subject: 'An offer for Dana Cohen' }])
    }
    assert.deepEqual(errors, [])
  })
}

// a new installation has no mailbox: the draft is there all the same, and sending it leads to the one thing that is missing
for (const [width, height] of [[1366, 900], [390, 844]]) {
  test(`a draft without a mailbox: Send becomes Connect Gmail, and what was typed waits there after it, at ${width}`, { timeout: limit(90000) }, async ({ signal }) => {
    const errors = [], phone = width === 390
    for await (const { page } of browserSession({ width, height }, errors, { signal })) {
      page.setDefaultTimeout(8000)
      const unsent = frames.map(f => f.data.notes ? { ...f, data: { ...f.data, notes: [{ ...f.data.notes[0], from: '' }] } } : f)
      const show = more => page.evaluate(a => { window.__posts = []; window.__show(a) }, { frames: unsent, phone, setup: { many: true, liveFrames: true, places: true, customers, people: [], ...more } })
      const mail = page.getByTestId('chat2-mail'), words = page.getByRole('textbox', { name: 'Draft text' }), send = mail.getByTestId('chat2-draft-send')
      const read = async () => {
        if (phone) await page.getByTestId('chat2-draft').getByRole('button').click()
        else await page.getByTestId('chat2-mail-card').getByRole('button', { name: 'Edit', exact: true }).click()
        await words.waitFor()
      }
      await show({ noMailbox: true })
      await read()
      assert.deepEqual(await mail.locator('dt').allInnerTexts(), ['To', 'Name'], 'no line for a sender that is not there')
      await page.waitForFunction(() => document.querySelector('[data-testid="client-box-mail"] input').value === 'dana@example.org')
      await words.fill((await words.inputValue()) + ' See you soon.')
      await send.click()
      const connect = mail.getByRole('button', { name: 'Connect Gmail' })
      await connect.waitFor()
      assert.equal(await mail.getByRole('alert').innerText(), 'No Gmail is connected for sending.')
      assert.equal(await send.count() + await mail.getByTestId('chat2-draft-save').count(), 0, 'nothing else to press that can not work')
      if (process.env.KALMEX_SHOTS) { await page.waitForTimeout(400); await page.screenshot({ path: `${process.env.KALMEX_SHOTS}/client-${width}-connect.png` }) }
      await connect.click()
      await page.waitForFunction(() => window.__places?.at(-1) === 'connections')
      assert.equal(await page.evaluate(() => JSON.parse(sessionStorage.getItem('kalmex.connections.from')).cid.length > 0), true, 'the way back is this chat')
      // back from Google: a new page, the same draft
      await page.reload()
      await page.waitForFunction(() => typeof window.__show === 'function')
      await show({})
      await read()
      assert.equal(await words.inputValue(), 'Hi Dana Cohen,\n\nWe are offering 50% off all our services. See you soon.')
      assert.equal(await mail.getByTestId('client-box-mail').getByRole('combobox').inputValue(), 'dana@example.org')
      await send.click()
      await page.waitForFunction(() => window.__posts.some(p => p.path.endsWith('/ask')))
      assert.deepEqual(await page.evaluate(() => window.__posts.find(p => p.path.endsWith('/ask')).body), { request_id: 'q2', do: 'send',
        text: 'Hi Dana Cohen,\n\nWe are offering 50% off all our services. See you soon.', to: 'dana@example.org', subject: 'An offer for Dana Cohen' })
    }
    assert.deepEqual(errors.filter(e => !/422/.test(e)), [])
  })
}

// whatever else a letter leaves open is a row too: what Kalmex knows that fits, and a field
const known = { 'due date': [{ value: '4 January 2027', note: 'In 7 days' }, { value: '11 January 2027', note: 'In 14 days' }], amount: [{ value: '$400', note: 'Logo' }, { value: '$90', note: 'Printing' }], 'invoice number': [] }
const reminder = 'Hi Dana,\n\nInvoice [invoice number] of $[amount] was due on [due date].\nPlease pay $[amount] this week, or call [your colleague].'
for (const [width, height] of [[1366, 900], [390, 844]]) {
  test(`every open place of a draft is chosen or typed, and Send waits for the last one, at ${width}`, { timeout: limit(90000) }, async ({ signal }) => {
    const errors = [], phone = width === 390
    for await (const { page } of browserSession({ width, height }, errors, { signal })) {
      page.setDefaultTimeout(8000)
      const shot = async name => { if (process.env.KALMEX_SHOTS) { await page.waitForTimeout(400); await page.screenshot({ path: `${process.env.KALMEX_SHOTS}/places-${width}-${name}.png` }) } }
      const letters = [received(1, 'q1', 'remind Dana of the invoice'), ev(2, 'answer.committed', 'q1', { kind: 'answer', text: 'The reminder is ready.',
        notes: [{ key: 'mail.draft', draft_id: 'd1', from: 'info@example.org', to: 'dana@example.org', subject: 'Invoice [Invoice Number]', text: reminder, files: [] }] }), ev(3, 'request.state', 'q1', { state: 'answered' }),
      received(4, 'q2', 'write it here'), ev(5, 'answer.committed', 'q2', { kind: 'answer', text: 'Subject: Invoice\n\nHi [Client name],\n\nPlease pay **[amount]** by [due date]. See [1].' }), ev(6, 'request.state', 'q2', { state: 'answered' })]
      await page.evaluate(a => { window.__posts = []; window.__show(a) }, { frames: letters, phone, setup: { many: true, liveFrames: true, customers, people, known } })
      const mail = page.getByTestId('chat2-mail'), words = page.getByRole('textbox', { name: 'Draft text' }), list = page.getByTestId('box-list')
      await page.getByTestId('chat2-draft').waitFor()
      await shot('card')
      if (!phone && process.env.KALMEX_SHOTS) { await page.waitForTimeout(1500); await shot('card2') }
      if (phone) await page.getByTestId('chat2-draft').getByRole('button').click()
      else await page.getByTestId('chat2-mail-card').getByRole('button', { name: 'Edit', exact: true }).click()
      await words.waitFor()
      const send = mail.getByTestId('chat2-draft-send'), rows = mail.getByTestId('place-box'), row = n => rows.nth(n).getByRole('combobox')
      assert.deepEqual(await mail.locator('dt').allInnerTexts(), ['From', 'To', 'Invoice number', 'Amount', 'Due date', 'Your colleague'], 'who first, then each place once, in the order of the letter')
      assert.ok(await send.isDisabled())
      await shot('open')
      // one that is known, by its row
      await row(2).click()
      await list.getByText('In 14 days').waitFor()
      const box = await list.boundingBox()
      assert.ok(box.x >= 0 && box.x + box.width <= width && box.y >= 0 && box.y + box.height <= height, JSON.stringify(box))
      await shot('list')
      await list.getByRole('button', { name: /4 January 2027/ }).click()
      await list.waitFor({ state: 'detached' })
      // the sum stands in both of its lines, its sign once
      await row(1).fill('logo')
      assert.equal(await list.locator('[data-row]').count(), 1)
      await list.getByRole('button', { name: /\$400/ }).click()
      assert.equal(await words.inputValue(), reminder.replaceAll('$[amount]', '$400').replace('[due date]', '4 January 2027'))
      // nothing is known: what is typed stands in the letter at once
      await row(0).pressSequentially('INV-1042')
      assert.match(await mail.getByRole('heading').innerText(), /Invoice INV-1042/)
      assert.ok(await send.isDisabled(), 'one is left')
      // a change by hand keeps the places: another date can still be chosen
      await words.fill((await words.inputValue()).replace('this week', 'soon'))
      await row(2).click()
      await list.getByRole('button', { name: /11 January 2027/ }).click()
      await row(3).click()
      await list.getByRole('button', { name: 'Remove from the text' }).click()
      const done = 'Hi Dana,\n\nInvoice INV-1042 of $400 was due on 11 January 2027.\nPlease pay $400 soon, or call.'
      assert.equal(await words.inputValue(), done)
      assert.equal(await row(3).getAttribute('placeholder'), 'Removed')
      assert.ok(await send.isEnabled())
      await shot('done')
      await send.click()
      await mail.waitFor({ state: 'detached' })
      assert.deepEqual(await page.evaluate(() => window.__posts.filter(p => p.path.endsWith('/ask')).map(p => p.body)), [{ request_id: 'q1', do: 'send', text: done, subject: 'Invoice INV-1042',
        filled: { 'invoice number': 'INV-1042', amount: '$400', 'due date': '11 January 2027', 'your colleague': '' } }])
      assert.ok((await page.evaluate(() => window.__places_asked)).includes('due date en'))

      // a letter that stands in the answer itself: the same control in its lines
      const answer = page.locator('[data-request-id="q2"]').getByTestId('chat2-answer-text').first(), inline = answer.getByTestId('place-pick')
      assert.deepEqual((await inline.allInnerTexts()).map(x => x.replace(/\u2060/g, '')), ['Amount', 'Due date'])
      await inline.first().click()
      await list.getByRole('button', { name: /\$90/ }).click()
      assert.match(await answer.innerText(), /Please pay \$90[\s\u2060]*by/)
      await shot('answer')
    }
    assert.deepEqual(errors, [])
  })
}

// asked for a change: the old version is gone, the new one stands in the chat, and it leaves through the mailbox they choose
for (const [width, height] of [[1366, 900], [390, 844]]) {
  test(`a draft that was written anew opens in place of the old one, and goes from the mailbox that is chosen, at ${width}`, { timeout: limit(90000) }, async ({ signal }) => {
    const errors = [], phone = width === 390
    for await (const { page } of browserSession({ width, height }, errors, { signal })) {
      page.setDefaultTimeout(8000)
      const note = (text, more) => ({ key: 'mail.draft', draft_id: 'd1', from: 'info@example.org', to: 'dana@example.org', subject: 'Good day', text, files: [], ...more })
      const old = '\u05d4\u05d9\u05d9 \u05d3\u05e0\u05d4,\n\u05d9\u05d5\u05dd \u05d8\u05d5\u05d1!\nCohen Ltd', anew = old.replace('!', ' \u05d5\u05e0\u05e2\u05d9\u05dd!')
      const first = [received(1, 'q1', 'wish Dana a good day'), ev(2, 'answer.committed', 'q1', { kind: 'answer', text: 'The draft is ready.', notes: [note(old)] }), ev(3, 'request.state', 'q1', { state: 'answered' })]
      const show = more => page.evaluate(a => { window.__posts = []; window.__show(a) }, { frames: first, phone, setup: { many: true, liveFrames: true, customers, people, mailboxes: ['info@example.org', 'sales@example.org'], replyOnSend: 'I changed it.', replyNotes: [note(anew)], ...more } })
      const mail = page.getByTestId('chat2-mail'), words = page.getByRole('textbox', { name: 'Draft text' }), say = page.getByRole('textbox', { name: /Ask Kalmex/ })
      const edit = async () => {
        if (phone) await page.getByTestId('chat2-draft').first().getByRole('button').click()
        else await page.getByTestId('chat2-mail-card').getByRole('button', { name: 'Edit', exact: true }).click()
        await words.waitFor()
      }
      const ask = async () => { await say.fill('some more good words'); await say.press('Enter') }
      for (const open of [true, false]) {
        await show({ chat: open ? 'a' : 'b' })
        await page.getByTestId('chat2-draft').waitFor()
        assert.equal(await mail.count(), 0, 'a chat that is opened again opens no mail by itself')
        if (open) { await edit(); assert.equal(await words.inputValue(), old) }
        await ask()
        await page.waitForFunction(text => document.querySelector('[data-testid="chat2-mail"] textarea')?.value === text, anew)
        assert.equal(await mail.count(), 1)
        if (!phone) assert.equal(await page.getByTestId('chat2-mail-card').count(), 1, 'one card, at the message that wrote it last')
        assert.equal(await say.evaluate(el => el === document.activeElement), true, 'who goes on writing is not disturbed')
        await page.keyboard.press('Tab')
        await mail.getByRole('button', { name: 'Close mail' }).click()
        await page.waitForTimeout(300)
        assert.equal(await mail.count(), 0, 'closed, it stays closed')
      }
      // one side for the whole text, its first word's: the name of the business stands at the right under the Hebrew
      await edit()
      const field = await words.evaluate(el => [getComputedStyle(el).direction, getComputedStyle(el).unicodeBidi])
      assert.deepEqual(field, ['rtl', 'isolate'])
      const from = mail.getByTestId('sender-box').getByRole('combobox')
      assert.equal(await from.inputValue(), 'info@example.org')
      await from.click()
      const list = page.getByTestId('box-list')
      assert.deepEqual((await list.locator('[data-row]').allInnerTexts()).map(x => x.trim()), ['info@example.org', 'sales@example.org'])
      await from.pressSequentially('x')
      assert.equal(await from.inputValue(), 'info@example.org', 'a sender is chosen, never typed')
      if (process.env.KALMEX_SHOTS) { await page.waitForTimeout(300); await page.screenshot({ path: `${process.env.KALMEX_SHOTS}/from-${width}.png` }) }
      await list.getByRole('button', { name: 'sales@example.org' }).click()
      assert.equal(await from.inputValue(), 'sales@example.org')
      await page.evaluate(() => { window.__posts = [] })
      await mail.getByTestId('chat2-draft-send').click()
      await page.waitForFunction(() => window.__posts.some(p => p.path.endsWith('/ask')))
      const body = await page.evaluate(() => window.__posts.find(p => p.path.endsWith('/ask')).body)
      assert.deepEqual([body.do, body.sender, body.to], ['send', 'sales@example.org', undefined])
    }
    assert.deepEqual(errors, [])
  })
}

// what is typed in the window is the draft (owner, 28 Dec 2026: a picture was asked for, and the words they had typed were gone)
for (const [width, height] of [[1366, 900], [390, 844]]) {
  test(`words typed into a draft are kept when the window is left, and an AI's other words can be taken back, at ${width}`, { timeout: limit(90000) }, async ({ signal }) => {
    const errors = [], phone = width === 390
    for await (const { page } of browserSession({ width, height }, errors, { signal })) {
      page.setDefaultTimeout(8000)
      const note = { key: 'mail.draft', draft_id: 'd1', from: 'info@example.org', to: 'dana@example.org', subject: 'Good day', text: 'Have a good day.', files: [] }
      const first = [received(1, 'q1', 'wish Dana a good day'), ev(2, 'answer.committed', 'q1', { kind: 'answer', text: 'The draft is ready.', notes: [note] }), ev(3, 'request.state', 'q1', { state: 'answered' })]
      const show = more => page.evaluate(a => { window.__posts = []; window.__drafts = a.setup.keep ? window.__drafts : {}; window.__show(a) }, { frames: first, phone, setup: { many: true, liveFrames: true, customers, people, mailboxes: [], ...more } })
      const mail = page.getByTestId('chat2-mail'), words = page.getByRole('textbox', { name: 'Draft text' }), say = page.getByRole('textbox', { name: /Ask Kalmex/ })
      const edit = async () => {
        if (phone) await page.getByTestId('chat2-draft').first().getByRole('button').click()
        else await page.getByTestId('chat2-mail-card').getByRole('button', { name: 'Edit', exact: true }).click()
        await words.waitFor()
      }
      const kept = () => page.evaluate(() => window.__posts.filter(p => p.body.do === 'keep').map(p => p.body))
      await show()
      await edit()
      assert.equal(await mail.getByTestId('chat2-draft-before').count(), 0, 'nothing was changed yet')
      await say.click()
      await page.waitForTimeout(200)
      assert.deepEqual(await kept(), [], 'nothing typed, nothing kept')
      await words.fill('My very own words.')
      await mail.getByTestId('chat2-draft-copy').focus()
      await page.waitForTimeout(200)
      assert.deepEqual(await kept(), [], 'still in the window')
      await say.click()
      await page.waitForFunction(() => window.__posts.some(p => p.body.do === 'keep'))
      assert.deepEqual(await kept(), [{ request_id: 'q1', do: 'keep', text: 'My very own words.' }])
      assert.equal(await words.inputValue(), 'My very own words.')
      await words.click(); await say.click(); await page.waitForTimeout(200)
      assert.equal((await kept()).length, 1, 'the same words are kept once')
      // closed with other words: they are there when it is opened again, also in a new window of the chat
      await words.fill('My last words.')
      await mail.getByRole('button', { name: 'Close mail' }).click()
      await page.waitForFunction(() => window.__drafts?.d1?.text === 'My last words.')
      await edit()
      assert.equal(await words.inputValue(), 'My last words.')
      await show({ keep: true, chat: 'again' })
      await page.getByTestId('chat2-draft').waitFor()
      await edit()
      await page.waitForFunction(() => document.querySelector('[data-testid="chat2-mail"] textarea').value === 'My last words.')
      // what is sent leaves nothing behind it that would change the mail that goes out
      await words.fill('My last words!')
      await page.evaluate(() => { window.__posts = [] })
      await mail.getByTestId('chat2-draft-send').click()
      await mail.waitFor({ state: 'detached' })
      await page.waitForTimeout(300)
      assert.deepEqual((await page.evaluate(() => window.__posts.map(p => p.body))).map(b => [b.do, b.text]), [['send', 'My last words!']])
      // an AI wrote other words: one press brings back what stood there before
      await show({ chat: 'changed', stored: { subject: 'Good day', from: 'info@example.org', to: 'dana@example.org', files: [], text: 'A red heart for you.', before: 'My last words.' } })
      await page.getByTestId('chat2-draft').waitFor()
      await edit()
      await page.waitForFunction(() => document.querySelector('[data-testid="chat2-mail"] textarea').value === 'A red heart for you.')
      if (process.env.KALMEX_SHOTS) await page.screenshot({ path: `${process.env.KALMEX_SHOTS}/before-${width}.png` })
      await mail.getByRole('button', { name: 'The text before this change' }).click()
      assert.equal(await words.inputValue(), 'My last words.')
      assert.equal(await mail.getByTestId('chat2-draft-before').count(), 0)
    }
    assert.deepEqual(errors.filter(e => !/404/.test(e)), [])
  })
}
