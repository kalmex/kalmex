// The Connections window in a real browser, on a computer and a phone: what a person sees at rest (addresses, signs,
// a button only where something is wrong, and nothing that explains), what a row says once it is opened, and every way
// an account is connected, connected again, checked and ended.
import test from 'node:test'
import assert from 'node:assert/strict'
import { join } from 'node:path'
import { browserSession } from '../../hud/chat2/exchangeBrowser.mjs'
import { limit } from '../../testLimit.mjs'

const shots = process.env.KALMEX_CONNECTION_SHOTS      // a folder: a picture of every state at every size
const computer = { width: 1366, height: 768 }
const phone = { width: 375, height: 812 }
const ok = { status: 'connected', reason: '' }
const lost = { status: 'needs_reconnect', reason: 'scope_missing' }
const account = (id, name, { mail = ok, calendar = ok, services = ['calendar', 'drafts', 'mail'], ...rest } = {}) => ({ id, provider: 'google',
  account_name: name, label: name, services, status: 'connected', status_reason: null, service_states: { mail, drafts: mail, calendar }, ...rest })
const google = (reads, writes = reads[0] || null, change = {}) => ({ provider: 'google', configured: true, services: [
  { key: 'mail', tools: ['search_email', 'read_email', 'draft_message', 'send_email'], serves: 'owner', reads, writes, asks: ['mail', 'drafts'], modes: { send_email: 'ask' }, ...change },
  { key: 'calendar', tools: ['get_calendar', 'get_free_busy', 'add_calendar_block'], serves: 'owner', reads, writes, asks: ['calendar'], modes: { add_calendar_block: 'ask' }, ...change }] })
const view = (connections, provider, rest = {}) => ({ enabled: true, can_change: true, owner: true, reason: null, providers: [provider], connections, ...rest })
const office = account('a', 'office@alderpike.example')
const sales = account('b', 'sales@alderpike.example')
const two = view([office, { ...sales, service_states: { ...sales.service_states, calendar: lost } }], google(['a', 'b'], 'a'))

test('the Connections window: quiet at rest, opened, connected, ended, on a computer and a phone', { timeout: limit(180000) }, async () => {
  const problems = []
  for await (const { page } of browserSession(computer, problems, { fixturePath: '/connections-test.html' })) {
    let size = computer
    const show = async (what, answers = {}) => {
      await page.setViewportSize(size)
      await page.evaluate(([v, a]) => window.__show(v, a), [what, answers])
      await page.locator('[data-connection], [data-service], [data-line]').first().waitFor()
      await page.waitForTimeout(shots ? 900 : 0)      // the window's frame has arrived
      await page.evaluate(() => document.fonts.ready)
      // what a person sees: the outline that cuts the window's content follows its new size with the next picture
      await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
    }
    const shot = async (name) => { if (shots) await page.screenshot({ path: join(shots, `${name}-${size.width}.png`) }) }
    const win = page.getByTestId('connections-window')
    const row = (id) => page.locator(`[data-connection="${id}"]`)
    const button = (name, within = win) => within.getByRole('button', { name, exact: true })
    const said = async (of = win) => (await of.innerText()).replace(/\s+/g, ' ').trim()
    const calls = () => page.evaluate(() => window.calls)

    for (size of [computer, phone]) {
      // at rest: two addresses, the one button that is needed, and the row to add an account. No sentence at all.
      await show(two)
      await shot('two')
      const words = (await said()).replace(/^CONNECTIONS\s*/i, '')
      assert.equal(words, 'office@alderpike.example sales@alderpike.example Reconnect Add Google account')
      assert.equal(await row('a').locator('.k-menu__note .k-mark').count(), 2, 'the signs of what the account holds')
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'the page is wider than the screen')
      assert.deepEqual(await win.evaluate((el) => [...el.querySelectorAll('.k-menu__name')].filter((n) => n.scrollWidth > n.clientWidth + 1 || n.scrollHeight > n.clientHeight + 2).map((n) => n.textContent)), [], 'an address is cut off')
      // nothing lies on top of anything: every button of the window can be pressed where it stands
      const covered = await win.evaluate((el) => [...el.querySelectorAll('button')].filter((b) => b.offsetParent).map((b) => { const r = b.getBoundingClientRect()
        const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return b.contains(top) ? '' : b.textContent || b.getAttribute('aria-label') }).filter(Boolean))
      assert.deepEqual(covered, [])
      // a row opens wherever it is pressed: at its far end too
      const box = await row('a').locator('button').first().boundingBox()
      await page.mouse.click(box.x + box.width - 60, box.y + box.height / 2)
      await button('Disconnect', row('a')).waitFor()
      assert.match(await said(row('a')), /Gmail Search · Read · Draft replies · Send after your yes Google Calendar Read · Find free time · Add after your yes Disconnect$/)
      // the second account: new things go to the first one, and the row promises nothing else
      await button('Open sales@alderpike.example').click()
      assert.match(await said(row('b')), /^sales@alderpike\.example Reconnect Gmail Search · Read · Draft replies · Reply after your yes Google Calendar Permission missing Disconnect$/)
      await shot('two-open')
      // nothing connected yet: one press on the row, wherever on it
      await show(view([], google([])))
      await shot('none')
      assert.equal((await said()).replace(/^CONNECTIONS\s*/i, ''), 'Gmail Connect Google Calendar Connect')
      const [word, action] = await page.evaluate(() => ['.k-menu__note', '.k-menu__icon'].map((q) => getComputedStyle(document.querySelector(q)).color))
      assert.equal(word, action, 'Connect looks like a note, not like something to press')
    }
    size = computer
    // Connect asks for that service only; Add asks for all of them; both leave for the provider's page
    const away = { authorize_url: `${page.url()}#signin` }
    await show(view([], google([])), { 'POST /connections/start': away })
    await button('Connect Gmail').click()
    await page.waitForURL(/#signin$/)
    assert.deepEqual(await calls(), [['POST', '/connections/start', { provider: 'google', services: ['mail', 'drafts'] }]])
    await show(view([office], google(['a'])), { 'POST /connections/start': away })
    await page.getByTestId('add-account-google').click()
    await page.waitForFunction(() => window.calls.length === 1)
    assert.deepEqual((await calls())[0][2], { provider: 'google', services: ['mail', 'drafts', 'calendar'] })
    // an account with Gmail only leaves the calendar to connect
    await show(view([account('a', 'office@alderpike.example', { services: ['mail', 'drafts'] })], google(['a'])))
    assert.equal((await said()).replace(/^CONNECTIONS\s*/i, ''), 'office@alderpike.example Google Calendar Connect Add Google account')

    // Reconnect stands beside the row and does not open it
    await show(two, { 'POST /connections/b/reconnect': away })
    await button('Reconnect').click()
    await page.waitForFunction(() => window.calls.length === 1)
    assert.deepEqual((await calls())[0].slice(0, 2), ['POST', '/connections/b/reconnect'])
    assert.equal(await row('b').getAttribute('data-open'), 'false')

    // a problem that signing in again does not fix: it is named, with Check now and no Reconnect
    const limited = { status: 'error', reason: 'rate_limited' }
    await show(view([account('a', 'office@alderpike.example', { mail: limited, status: 'error', status_reason: 'rate_limited' })], google(['a'])),
      { 'POST /connections/a/check': { view: view([office], google(['a'])) } })
    await shot('problem')
    assert.match(await said(row('a')), /^office@alderpike\.example Problem Check now$/)
    assert.equal(await button('Reconnect').count(), 0)
    await button('Check now').click()
    await page.locator('[data-connection="a"][data-state="connected"]').waitFor()

    // Disconnect: it names what ends, Keep it changes nothing, the yes ends the account
    await show(view([office], google(['a'])), { 'DELETE /connections/a': { view: view([], google([])) } })
    await button('Open office@alderpike.example').click()
    await button('Disconnect', row('a')).click()
    assert.match(await said(row('a')), /Disconnect Gmail, Google Calendar\? Keep it Yes, disconnect$/)
    await shot('disconnect')
    await button('Keep it').click()
    assert.deepEqual(await calls(), [])
    await button('Disconnect', row('a')).click()
    await button('Yes, disconnect').click()
    await row('a').waitFor({ state: 'detached' })
    assert.deepEqual((await calls()).map((c) => c.slice(0, 2)), [['DELETE', '/connections/a']])
    // the provider could not be reached: said, with the one way on
    await show(view([office], google(['a'])), { 'DELETE /connections/a': { error: 'revoke_unreachable' } })
    await button('Open office@alderpike.example').click()
    await button('Disconnect', row('a')).click()
    await button('Yes, disconnect').click()
    await button('Remove without ending the access').waitFor()

    // what is switched off is not promised; what runs without asking is said
    await show(view([office], google(['a'], 'a', { modes: { send_email: 'off', add_calendar_block: 'auto' } })))
    await button('Open office@alderpike.example').click()
    assert.match(await said(row('a')), /Gmail Search · Read · Draft replies Google Calendar Read · Find free time · Add without asking Disconnect$/)

    // a member: one line, the same whether or not an account exists, and no button
    await show(view([], google([]), { can_change: false, owner: false, reason: 'owner_only' }))
    await shot('member')
    assert.equal((await said()).replace(/^CONNECTIONS\s*/i, ''), 'Only an owner sees which accounts are connected.')
    // an admin who is no owner: their own account, and that only owners can ask about it
    await show(view([office], google(['a']), { owner: false, reason: 'owner_only' }))
    await button('Open office@alderpike.example').click()
    assert.match(await said(row('a')), /Gmail Only owners can ask about it Google Calendar Only owners can ask about it Disconnect$/)
  }
  assert.deepEqual(problems, [])
})

test('Connections that can not be loaded say so, and Try again loads them', { timeout: limit(60000) }, async () => {
  const problems = []
  for await (const { page } of browserSession(computer, problems, { fixturePath: '/connections-test.html' })) {
    for (const error of ['', 'connections_unavailable']) {
      await page.evaluate(([v, a]) => window.__show(v, a), [two, { 'GET /connections': { error, times: 1 } }])
      await page.getByTestId('connections-retry').waitFor()
      assert.match(await page.getByTestId('connections-window').getByRole('alert').first().innerText(), /\w+ \w+/)
      if (shots) await page.screenshot({ path: join(shots, `not-loaded-${error || 'plain'}.png`) })
      await page.getByTestId('connections-retry').click()
      await page.locator('[data-connection="a"]').waitFor()
      assert.equal(await page.getByTestId('connections-window').getByRole('alert').count(), 0)
    }
  }
  assert.deepEqual(problems, [])
})
