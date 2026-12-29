// S28 - CHAT-PANEL-NARROW fix 2 (check 2, M3): a layout switch keeps what the person is doing. The chat is drawn as the
// app draws its workspace (the phone page or the HUD by the app's one switch, shell/phone.js PHONE, each its own screen
// and runtime, under the chat's one store, hud/chat2/chatKeep.js). The person reads above the newest line, types words
// without sending them and opens the report (then, again, the model menu); the window crosses every edge of the phone
// switch on both axes, to the other side and back; after every crossing the other layout is drawn and the words, the
// open report or menu and the place read are all still there.
import test from 'node:test'
import { readFileSync } from 'node:fs'
import assert from 'node:assert/strict'
import { timedExchangeFile } from './exchangeFileBudget.mjs'
import { ev, received, routing } from './eventFakes.mjs'
import { CASES } from './exchangeCaseFakes.mjs'
import { browserSession, keptAcrossSwitches } from './exchangeBrowser.mjs'
import { limit } from '../../testLimit.mjs'

const timeout = limit(200000)
test('the chat keeps its state across layout switches (real browser)', { timeout },
  timedExchangeFile(import.meta.url, timeout, async () => {
    const { problems, crossings } = await keptAcrossSwitches()
    console.log(`crossed: ${crossings.length} sizes`)
    assert.ok(crossings.length >= 12, `crossings: ${crossings.join('; ')}`)
    assert.deepEqual(problems, [])
  }))

test('a long PDF waits for confirmation before send, including after changing layout', async () => {
  const problems = []
  const desktop = { width: 1366, height: 768 }
  for await (const { page, resize } of browserSession(desktop, problems)) {
    await page.evaluate(frames => window.__show({ frames, follow: true,
      setup: { pdf: { page_count: 30, confirm: true } } }), CASES.words.frames)
    await page.getByTestId('chat2-answer-text').waitFor()
    const send = page.getByTestId('chat2-send')
    await page.getByTestId('chat2-input').fill('Summarize this invoice')
    await page.locator('input[type=file]').first().setInputFiles({
      name: 'invoice.pdf', mimeType: 'application/pdf', buffer: Buffer.from('fixture'),
    })
    await page.getByText('Yes, read the PDF').waitFor()
    await page.getByTestId('chat2-input').press('Enter')
    assert.ok(await send.isDisabled())
    assert.equal(await page.evaluate(() => window.__picturesSent), undefined)
    await resize({ width: 390, height: 844 })
    await page.locator('main[data-phone="true"]').waitFor()
    await page.getByText('Yes, read the PDF').click()
    await page.getByText('30 pages', { exact: true }).waitFor()
    await send.click()
    await page.waitForFunction(() => window.__picturesSent?.length)
    assert.deepEqual(await page.evaluate(() => window.__picturesSent), [['p1']])
  }
  assert.deepEqual(problems, [])
})

test('forgotten turns can be reviewed, restored or permanently erased while the yes stays visible', async () => {
  const problems = []
  const fact = { id: 'f1', status: 'forgotten', label: 'Office hours', value: '08:30 to 17:00',
    origin: { said_at: '2026-12-21T06:30Z' }, forgotten_by: 'unknown-member-id', forgotten_at: '2026-12-21T07:04Z',
    can_change: true, can_erase: true, can_restore: true }
  const frames = [], marks = []
  for (const [id, message, text, role] of [
    ['q1', 'Remember our office hours are 08:30 to 17:00.', 'I saved the office hours.', 'source'],
    ['q2', 'Forget our office hours.', 'You can restore it later. Reply yes to forget it.', 'request'],
    ['q3', 'Yes', 'Forgot 1 fact.'],
  ]) {
    const n = frames.length + 1
    frames.push(received(n, id, message), ev(n + 1, 'request.outcome', id, { outcome: 'answer', routing: routing() }),
      ev(n + 2, 'answer.committed', id, { kind: 'answer', text, text_chars: text.length, reply_to_seq: n,
        notes: [], links: [], outputs: [], option: '', cost_usd: null }), ev(n + 3, 'request.state', id, { state: 'answered' }))
    if (role) marks.push({ turn_id: id, kind: 'forgotten', fact_id: fact.id, role, label: fact.label, at: fact.forgotten_at })
  }
  for (const width of [390, 1366]) for await (const { page } of browserSession({ width, height: width === 390 ? 844 : 768 }, problems)) {
    const show = () => page.evaluate(data => window.__show(data),
      { frames, setup: { marks, fact, preview: { mark: 'test', removing: [fact, { ...fact, id: 'f0', value: '08:00 to 16:00' }],
        staying: [{ ...fact, id: 'f2', value: '09:00 to 18:00' }] }, erasedAt: '2026-12-21T07:18Z' }, phone: width === 390 })
    const marker = page.getByTestId('fact-forgotten').first()
    await show()
    await marker.click()
    assert.ok((await page.getByTestId('fact-review').innerText()).includes(fact.value))
    assert.match(await page.getByTestId('fact-review').innerText(), /a member/)
    await page.getByTestId('fact-erase').click()
    await page.getByText('Office hours: 09:00 to 18:00 stays.').waitFor()
    assert.match(await page.getByTestId('fact-review').innerText(), /08:00 to 16:00/)
    if (process.env.KALMEX_FACT_SHOTS) {
      await page.waitForTimeout(700)
      await page.screenshot({ path: process.env.KALMEX_FACT_SHOTS + '/' + width + '.png' })
    }
    await page.getByTestId('fact-apply').click()
    await page.getByTestId('fact-erased').nth(1).waitFor()
    const transcript = await page.locator('body').innerText()
    assert.ok(!transcript.includes(fact.value) && transcript.includes('Forgot 1 fact.'))
    await show()
    await marker.click()
    await page.getByTestId('fact-apply').click()
    await marker.waitFor({ state: 'detached' })
    assert.ok((await page.locator('body').innerText()).includes(fact.value))
  }
  assert.deepEqual(problems, [])
})

test('CSV and text are bound by id with name and size above the unchanged question', async () => {
  const problems = []
  const question = 'Total Amount and Quantity'
  const orders = process.env.FILE_SOURCE_ORDERS
  const buffer = orders ? readFileSync(orders) : Buffer.from('Amount,Quantity\n12,1')
  const replyOnSend = orders ? 'Amount 8,377.15 and Quantity 116 from 15 rows.' : 'Amount 12 and Quantity 1 from one row.'
  for await (const { page, resize } of browserSession({ width: 1366, height: 768 }, problems)) {
    for (const [width, height] of [[1366, 768], [1920, 1080], [390, 844]]) {
      await resize({ width, height })
      await page.evaluate(({ frames, replyOnSend }) => window.__show({ frames, phone: window.innerWidth === 390,
        setup: { replyOnSend } }), { frames: CASES.words.frames, replyOnSend })
      await page.getByTestId('chat2-input').fill(question)
      await page.locator('input[type=file]').first().setInputFiles([
        { name: 'orders-december.csv', mimeType: 'text/csv', buffer },
        { name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('Private notes') },
      ])
      await page.locator('[data-hud="attachments"] [data-state="ready"]').nth(1).waitFor()
      if (process.env.FILE_SOURCE_PROOF) await page.screenshot({ path: process.env.FILE_SOURCE_PROOF + '/' + width + '-draft.png' })
      await page.getByTestId('chat2-send').click()
      const sent = page.getByTestId('chat-sent-pictures').last()
      await sent.getByText('orders-december.csv').waitFor({ timeout: 10000 })
      assert.ok((await sent.innerText()).includes(buffer.length + ' bytes'))
      assert.match(await sent.innerText(), /notes.txt/)
      assert.equal(await page.evaluate(() => window.__attachedMessage), question)
      assert.equal(await page.evaluate(() => window.__picturesSent[0].length), 2)
      await sent.waitFor()
      assert.ok(await sent.evaluate(el => el.scrollWidth <= el.clientWidth + 1))
      if (process.env.FILE_SOURCE_PROOF) await page.screenshot({ path: process.env.FILE_SOURCE_PROOF + '/' + width + '.png' })
    }
  }
  assert.deepEqual(problems, [])
})
