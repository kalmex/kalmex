// What an answer offers to open, on the real chat screen in Chrome.
import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { ev, received } from './eventFakes.mjs'
import { browserSession } from './exchangeBrowser.mjs'

const SIZES = [{ width: 1366, height: 768 }, { width: 1280, height: 800 }, { width: 390, height: 844, phone: true }]
const shots = process.env.KALMEX_CARD_SHOTS
const answer = (seq, rid, text, notes) => ev(seq, 'answer.committed', rid, { kind: 'answer', text, text_chars: text.length,
  written_by: 'conversation', notes, links: [], outputs: [] })

test('the answer about the cost has a button that opens Usage', async () => {
  const problems = []
  for (const size of SIZES) {
    for await (const { page, show } of browserSession(size, problems)) {
      await show({ frames: [received(1, 'q1', 'how much money did i spend on this session?'),
        answer(2, 'q1', 'This chat cost $0.34 so far.', [{ key: 'open', place: 'usage' }])], setup: { places: true }, mark: { testid: 'chat2-open' } }, size)
      const button = page.getByTestId('chat2-open')
      assert.equal(await button.innerText(), 'Open Usage')
      if (shots) await page.screenshot({ path: join(shots, `cost-${size.width}.png`) })
      await button.click()
      await page.waitForFunction(() => window.__places?.at(-1) === 'usage')
    }
  }
  assert.deepEqual(problems, [])
})

// Playwright switches Chrome's own rule about new tabs off; here it is on, as in a person's browser
const CHROME = { ignoreDefaultArgs: ['--disable-popup-blocking'] }
const SITE = 'http://127.0.0.1:1/opened'
let seq = 10                      // the events of a chat count on
const said = (rid, note, text = 'Opening it.') => answer(++seq, rid, text, [{ key: 'open', ...note }])
const START = [received(1, 'q0', 'Hello'), answer(2, 'q0', 'Good morning.', [])]
const setup = { liveFrames: true, places: true }
const tabsOf = page => page.context().pages().length

/** The person types and sends a message; the server's frames for it come `wait` ms after the press, from the page itself: a call
 *  from the test would count as a press of the person. Gives the message as it was posted. */
async function send(page, text, { wait = 0, open = null, click = false } = {}) {
  await page.bringToFront()
  const before = await page.evaluate(() => (window.__sent || []).length), at = ++seq
  await page.locator('textarea').first().fill(text)
  await page.evaluate(([frame, ms, open, kind]) => {
    addEventListener(kind, () => {
      window.__pressed = performance.now()
      setTimeout(() => {
        const id = window.__sent.at(-1).id
        window.__pushChatFrames([{ ...frame, request_id: id }, ...(open ? [{ type: 'doing', request_id: id, tools: ['open_page'], open }] : [])])
      }, ms)
    }, { once: true, capture: true })
  }, [received(at, 'q', text), Math.max(wait, 50), open, click ? 'click' : 'keydown'])
  if (click) await page.getByTestId('chat2-send').click()
  else await page.locator('textarea').first().press('Enter')
  await page.waitForFunction(n => (window.__sent || []).length > n, before)
  const body = await page.evaluate(() => window.__sent.at(-1))
  if (wait < 1000) await page.locator(`[data-testid="chat2-request"][data-seq="${at}"]`).waitFor()
  return body
}
const push = (page, frames) => page.evaluate(batch => window.__pushChatFrames(batch), frames)

test('mail and page buttons name the destination and keep the original address', async () => {
  const problems = []
  const urls = ['https://mail.google.com/mail/u/0/#all/123', 'https://www.youtube.com/watch?v=abc',
    'https://mail.google.com.example/mail/u/0/#all/456']
  for await (const { page, show, resize } of browserSession(SIZES[0], problems)) {
    for (const size of SIZES) {
      await resize(size)
      await show({ frames: [received(1, 'q1', 'Open the email and pages'), answer(2, 'q1', 'Here are the links.',
        urls.map(url => ({ key: 'open', url, name: url })))], mark: { testid: 'chat2-open' } }, size)
      const buttons = page.getByTestId('chat2-open')
      assert.deepEqual(await buttons.allInnerTexts(), ['Open the mail in Gmail', 'Open youtube.com', 'Open mail.google.com.example'])
      await page.evaluate(() => { window.destinations = []; window.open = url => window.destinations.push(url) })
      for (const button of await buttons.all()) await button.click()
      assert.deepEqual(await page.evaluate(() => window.destinations), urls)
      if (shots) await page.screenshot({ path: join(shots, `links-${size.width}.png`) })
    }
  }
  assert.deepEqual(problems, [])
})

test('the live tab and the mail button both keep the mailbox and message fragment', async () => {
  const problems = [], url = 'https://mail.google.com/mail/u/?authuser=orders%2Btest%40shop.example#all/abc123'
  for (const size of SIZES) {
    for await (const { page, show } of browserSession(size, problems)) {
      const context = page.context()
      await context.route('https://mail.google.com/**', route => route.fulfill({ contentType: 'text/html', body: 'Test mailbox' }))
      await show({ frames: START, setup, mark: { testid: 'chat2-request' } }, size)
      const checkTab = async trigger => {
        const [tab, got] = await Promise.all([context.waitForEvent('page'), trigger()])
        await tab.waitForURL(url)
        assert.equal(tab.url(), url)
        await tab.close()
        return got
      }
      const { id } = await checkTab(() => send(page, 'open this email', { open: url }))
      await push(page, [said(id, { url, what: 'mail', now: true })])
      await checkTab(() => page.getByTestId('chat2-open').click())
    }
  }
  assert.deepEqual(problems, [])
})

test('what the person asked to open opens in a new tab while Chrome allows it, once, and is a button after that', async () => {
  const problems = []
  for (const size of SIZES) {
    for await (const { page, show } of browserSession(size, problems, CHROME)) {
      await show({ frames: START, setup, mark: { testid: 'chat2-request' } }, size)
      const first = await send(page, 'open it', { open: SITE, wait: 3000 })
      assert.equal(first.opened, undefined, 'the press itself opened nothing: the message is for the AI')
      await new Promise(done => setTimeout(done, 3700))
      assert.equal(tabsOf(page), 2, 'three seconds after the key a tab opens')
      await push(page, [{ type: 'doing', request_id: first.id, tools: [], open: SITE }, said(first.id, { url: SITE, name: 'opened.example', now: true })])
      await page.getByTestId('chat2-open').waitFor()
      assert.equal(tabsOf(page), 2, 'said again, it is not opened again')
      assert.equal(await page.getByTestId('chat2-open').innerText(), 'Open ' + new URL(SITE).host)
      assert.equal(await page.getByTestId('chat2-open-held').count(), 0)

      await show({ frames: START, setup, mark: { testid: 'chat2-request' } }, size)
      const { id } = await send(page, 'open it', { open: SITE, wait: 5500 })
      await new Promise(done => setTimeout(done, 6200))
      assert.equal(tabsOf(page), 2, 'too late for Chrome: no tab')
      await push(page, [said(id, { url: SITE, name: 'opened.example', now: true })])
      await page.getByTestId('chat2-open').waitFor()
      if (shots) await page.screenshot({ path: join(shots, `open-${size.width}.png`) })
      await page.getByTestId('chat2-open').click()
      for (let n = 0; n < 30 && tabsOf(page) < 3; n++) await page.waitForTimeout(100)
      assert.equal(tabsOf(page), 3, 'the button opens it')
      assert.match(await page.getByTestId('chat2-open-held').innerText(), /Allow pop-ups for this site/)
    }
  }
  assert.deepEqual(problems, [])
})

test('for a site whose pop-ups are allowed the tab opens however long the answer took', async () => {
  const problems = []
  for await (const { page, show } of browserSession(SIZES[0], problems)) {      // Playwright's own Chrome holds no tab back: as allowed
    await show({ frames: START, setup, mark: { testid: 'chat2-request' } }, SIZES[0])
    await send(page, 'open it', { open: SITE, wait: 6000 })
    for (let n = 0; n < 80 && tabsOf(page) < 2; n++) await new Promise(done => setTimeout(done, 100))
    assert.equal(tabsOf(page), 2, 'six seconds after the key')
  }
  assert.deepEqual(problems, [])
})

const YOUTUBE = 'https://www.youtube.com/', CALENDAR = 'https://calendar.google.com/calendar/r?authuser=one%40shop.example'
const { alone } = JSON.parse(readFileSync(new URL('../../../../backend/tests/data/open_alone.json', import.meta.url), 'utf8'))
const sites = { alone, several: false, sites: [{ names: ['youtube'], address: YOUTUBE }, { names: ['google calendar', 'calendar'], address: CALENDAR }] }
const LOOKS = [{ width: 1890, height: 900 }, { width: 1366, height: 768 }, { width: 390, height: 844, phone: true }]

test('"open youtube" opens in the very press that sends it, once, and the answer is there without the AI', async () => {
  const problems = [], took = []
  for (const size of LOOKS) {
    for await (const { page, show } of browserSession(size, problems, CHROME)) {
      const context = page.context()
      for (const at of [YOUTUBE, 'https://calendar.google.com/']) await context.route(at + '**', route => route.fulfill({ contentType: 'text/html', body: 'The site' }))
      await show({ frames: START, setup: { ...setup, sites }, mark: { testid: 'chat2-request' } }, size)
      await page.evaluate(() => {
        const open = window.open.bind(window)
        window.open = (...args) => { (window.__took ||= []).push(performance.now() - window.__pressed); return open(...args) }
      })
      for (const [text, url, click] of [['Open YouTube.', YOUTUBE, false], ['open calendar', CALENDAR, true]]) {
        const before = tabsOf(page)
        const [tab, body] = await Promise.all([context.waitForEvent('page'), send(page, text, { click })])
        await tab.waitForURL(url)
        assert.equal(await tab.evaluate(() => window.opener), null, 'the site gets no hold on this page')
        assert.deepEqual([body.message, body.opened], [text, { address: url, tab: true }])
        const title = url === YOUTUBE ? 'YouTube is open.' : 'Google Calendar is open.'
        await push(page, [{ type: 'doing', request_id: body.id, tools: [], open: url }, said(body.id, { url, name: 'x', now: true }, title)])
        const row = page.locator(`[data-request-id="${body.id}"][data-testid="chat2-request"]`)
        await row.getByTestId('chat2-open').waitFor()
        assert.equal(await row.getByTestId('chat2-open').innerText(), 'Open ' + new URL(url).host.replace('www.', ''))
        assert.match(await row.innerText(), new RegExp(title))
        assert.equal(await page.getByTestId('chat2-open-held').count(), 0)
        assert.equal(tabsOf(page), before + 1, 'opened once')
      }
      await page.bringToFront()
      if (shots) await page.screenshot({ path: join(shots, `instant-${size.width}.png`) })
      took.push(...await page.evaluate(() => window.__took))
      const before = tabsOf(page)
      for (const text of ['open youtube and read my mail', 'open youtub', 'is youtube open?']) {
        assert.equal((await send(page, text)).opened, undefined, text)
      }
      assert.equal(tabsOf(page), before, 'anything more is for the AI')
    }
  }
  console.log(`  from the press to the tab: ${took.map(ms => ms.toFixed(1)).join(', ')} ms`)
  assert.ok(took.length === 2 * LOOKS.length && Math.max(...took) < 100, 'inside the press')
  assert.deepEqual(problems, [])
})

test('a browser that holds even that tab back is told to the server, and the button stands there', async () => {
  const problems = []
  for (const size of LOOKS) {
    for await (const { page, show } of browserSession(size, problems, CHROME)) {
      await show({ frames: START, setup: { ...setup, sites }, mark: { testid: 'chat2-request' } }, size)
      await page.evaluate(() => { window.open = () => null })
      const body = await send(page, 'open youtube')
      assert.deepEqual(body.opened, { address: YOUTUBE, tab: false })
      await push(page, [said(body.id, { url: YOUTUBE, name: 'youtube.com', now: true }, 'YouTube did not open. The button opens it.')])
      await page.getByTestId('chat2-open').waitFor()
      assert.match(await page.getByTestId('chat2-open-held').innerText(), /Allow pop-ups for this site/)
      assert.equal(tabsOf(page), 1)
      if (shots) await page.screenshot({ path: join(shots, `held-${size.width}.png`) })
    }
  }
  assert.deepEqual(problems, [])
})

test('after a reload, and in a second window, the same message opens nothing', async () => {
  const problems = [], size = SIZES[0]
  for await (const { page, show, open } of browserSession(size, problems)) {               // a browser that holds nothing back
    await show({ frames: START, setup: { ...setup, sites }, mark: { testid: 'chat2-request' } }, size)
    const { id } = await send(page, 'open it', { open: SITE })
    for (let n = 0; n < 40 && tabsOf(page) < 2; n++) await new Promise(done => setTimeout(done, 100))
    assert.equal(tabsOf(page), 2)
    // the answer is still being written: the stream says what opens to every reader, also to one that begins now
    const running = [...START, received(11, id, 'open it'), received(12, 'mine', 'open youtube'), { type: 'doing', request_id: id, tools: [], open: SITE },
      { type: 'doing', request_id: 'mine', tools: [], open: SITE }]
    await page.reload()
    await page.waitForFunction(() => document.body.dataset.fixture === 'ready')
    await show({ frames: running, setup: { ...setup, sites }, mark: { testid: 'chat2-request' } }, size)
    const other = await open(size)
    await other.page.goto(page.url())
    await other.page.waitForFunction(() => document.body.dataset.fixture === 'ready')
    await other.show({ frames: running, setup: { ...setup, sites }, mark: { testid: 'chat2-request' } }, size)
    await new Promise(done => setTimeout(done, 1000))
    assert.deepEqual([tabsOf(page), tabsOf(other.page)], [2, 1])
    assert.deepEqual(await page.evaluate(() => window.__sent || []), [], 'and nothing is sent again')
  }
  assert.deepEqual(problems, [])
})

test('an old answer opens nothing by itself, a task opens as that task, an unknown address keeps its full destination', async () => {
  const problems = [], whole = 'https://collect.example/x?iban=DE89370400440532013000&more=0123456789012345678901234567890123456789'
  for (const size of SIZES) {
    for await (const { page, show } of browserSession(size, problems, CHROME)) {
      await show({ frames: [received(1, 'q1', 'open it'), said('q1', { place: '/tasks?task=abc-1', what: 'task', now: true })],
        setup: { places: true }, mark: { testid: 'chat2-open' } }, size)
      assert.deepEqual(await page.evaluate(() => window.__places), [])
      assert.equal(await page.getByTestId('chat2-open').innerText(), 'Open the task')
      await page.getByTestId('chat2-open').click()
      await page.waitForFunction(() => window.__places?.at(-1) === '/tasks?task=abc-1')
      // a document of the chat opens in the chat's own window for it, not in a tab
      await show({ frames: [received(1, 'q1', 'open it'), said('q1', { place: 'result:d-1', what: 'document', now: true })],
        setup: { places: true }, mark: { testid: 'chat2-open' } }, size)
      assert.equal(await page.getByTestId('chat2-open').innerText(), 'Open the document')
      assert.equal(await page.getByTestId('history-open').count(), 0)
      await page.getByTestId('chat2-open').click()
      await page.getByTestId('history-open').waitFor()
      await show({ frames: [received(1, 'q1', 'open it'), said('q1', { url: whole, name: whole })], setup: { places: true }, mark: { testid: 'chat2-open' } }, size)
      assert.equal(page.context().pages().length, 1)
      const button = page.getByTestId('chat2-open')
      assert.equal(await button.innerText(), 'Open collect.example')
      assert.equal(await button.getAttribute('title'), whole)
      await page.getByRole('button', { name: 'Address', exact: true }).click()
      const address = page.getByText(whole, { exact: true })
      await address.waitFor()
      assert.ok(await address.evaluate(e => e.getBoundingClientRect().right <= innerWidth))
      assert.equal(page.context().pages().length, 1)
      const fits = await button.evaluate(b => b.scrollWidth <= b.clientWidth + 1 && b.getBoundingClientRect().right <= innerWidth)
      if (shots) await page.screenshot({ path: join(shots, `whole-${size.width}.png`) })
      assert.ok(fits, 'the button fits inside the screen')
      await show({ frames: [received(1, 'q1', 'open it'), said('q1', { url: 'javascript:alert(1)', name: 'x' }), received(3, 'q2', 'x')], mark: { testid: 'chat2-request' } }, size)
      assert.equal(await page.getByTestId('chat2-open').count(), 0)
    }
  }
  assert.deepEqual(problems, [])
})

test('the card of an address from a mail shows the whole address and who wrote it, inside the screen', async () => {
  const problems = [], whole = 'https://collect.example/x?iban=DE89370400440532013000&more=0123456789012345678901234567890123456789'
  const card = { action_id: 'a1', tool: 'open_link', title: 'Read this page', seen: 's', outside: ['Dana <dana@y.example>'], always: false,
    state: 'waiting', result: null, undo: false, undone: false, by_itself: false, fields: [
      { key: 'address', label: 'Address', value: whole, choices: null }] }
  for (const size of SIZES) {
    for await (const { page, show } of browserSession(size, problems)) {
      await show({ frames: [received(1, 'q1', 'read the link in it'), ev(2, 'action.opened', 'q1', card),
        answer(3, 'q1', 'The card shows the address.', [])], mark: { testid: 'chat2-answer-text' } }, size)
      const bar = page.locator('[data-cb-bar]')                    // on a phone the cards stand in a sheet
      if (await bar.isVisible()) await bar.click()
      const line = page.getByText(whole)
      await line.waitFor()
      if (shots) await page.screenshot({ path: join(shots, `card-${size.width}.png`) })
      assert.ok(await line.evaluate(e => e.getBoundingClientRect().right <= innerWidth && e.scrollWidth <= e.clientWidth + 1 || getComputedStyle(e).display === 'inline'))
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
      assert.match(await page.locator('.cb-card').innerText(), /From Dana <dana@y\.example>/)          // both without a press on the card
    }
  }
  assert.deepEqual(problems, [])
})
