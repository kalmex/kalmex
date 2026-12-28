// Test 3: every word from a translation file. The marker test language (en-XA: every string 30% or
// more longer and wrapped in [[ ]]) on every screen: 0 unmarked strings, 0 cut-off text. Then the
// right-to-left test language (ar-XB): the layout mirrors. Then dates, numbers and money for the US,
// Germany and Israel.
import { test, expect } from '@playwright/test'
import { newPerson, uniqueEmail, outboxLink, shot } from './helpers.mjs'

const DATA = { name: 'Dana Test', business: 'Test Studio' }
const TYPED = 'hello'   // what the person types is theirs, not the app's

/** Words on screen (text, labels, hints read aloud) that did not come from the translation file. */
async function unmarked(page, data) {
  return page.evaluate((data) => {
    const marked = (s) => s.includes('[[') || s.includes(']]')
    const letters = (s) => /[A-Za-z]{2,}/.test(s)
    const known = (s) => data.some((d) => s.trim() === d || s.includes(d) && s.replace(d, '').replace(/[\s,.]/g, '') === '')
    const visible = (el) => {
      for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
        const cs = getComputedStyle(e)
        if (cs.display === 'none' || cs.visibility === 'hidden') return false
        if (e.hidden || e.getAttribute('aria-hidden') === 'true' && !e.closest('svg')) return false
      }
      return true
    }
    const out = []
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const s = n.nodeValue.replace(/\s+/g, ' ').trim()
      const el = n.parentElement
      if (!s || !el || ['SCRIPT', 'STYLE', 'NOSCRIPT'].includes(el.tagName)) continue
      if (!visible(el) || !letters(s) || marked(s) || known(s)) continue
      out.push(`text: ${s.slice(0, 80)}`)
    }
    for (const el of document.querySelectorAll('[aria-label], [placeholder], [title]')) {
      if (!visible(el)) continue
      for (const a of ['aria-label', 'placeholder', 'title']) {
        const v = el.getAttribute(a)
        if (v && letters(v) && !marked(v) && !known(v)) out.push(`${a}: ${v.slice(0, 80)}`)
      }
    }
    return out
  }, data)
}

/** Text that is cut off: clipped by its box, cut with an ellipsis, or pushed off the screen. */
async function cutOff(page) {
  return page.evaluate(() => {
    const out = []
    const W = innerWidth, H = innerHeight
    if (document.documentElement.scrollWidth > W + 1) out.push(`page scrolls sideways: ${document.documentElement.scrollWidth} > ${W}`)
    for (const el of document.querySelectorAll('body *')) {
      const cs = getComputedStyle(el)
      if (cs.display === 'none' || cs.visibility === 'hidden') continue
      const own = [...el.childNodes].some((c) => c.nodeType === 3 && c.nodeValue.trim()) || el.tagName === 'text'
      if (!own) continue
      const r = el.getBoundingClientRect()
      if (r.width <= 1 || r.height <= 1) continue                 // empty, or text only screen readers get
      const clips = (cs.overflowX !== 'visible' || cs.textOverflow === 'ellipsis') && el.tagName !== 'text'
      if (clips && el.scrollWidth > el.clientWidth + 1 && !['TEXTAREA', 'INPUT'].includes(el.tagName)) out.push(`clipped: ${el.textContent.trim().slice(0, 60)}`)
      if (r.right > W + 1 || r.left < -1) out.push(`off screen: ${el.textContent.trim().slice(0, 60)} (${Math.round(r.left)}..${Math.round(r.right)})`)
      if (r.bottom > H + 1 && cs.position === 'fixed') out.push(`below the screen: ${el.textContent.trim().slice(0, 60)}`)
    }
    return out
  })
}

// names that are not words of the app: the model box lists the providers' own model and company names
const NAMES = ['Anthropic', 'OpenAI', 'Google', 'Claude', 'GPT', 'Gemini']
const isName = (s) => NAMES.includes(s.trim().split(/\s+/)[0])   // "Claude Opus 5.5", "GPT 6.1 Sol", "Google"

async function check(page, label, names = []) {
  await page.waitForTimeout(400)
  const words = (await unmarked(page, [DATA.name, DATA.business, 'Dana', 'Kalmex', TYPED, ...names]))
    .filter((w) => !(names.length && isName(w.replace(/^text: /, ''))))
  const cut = await cutOff(page)
  expect.soft(words, `${label}: words not from the translation file`).toEqual([])
  expect.soft(cut, `${label}: cut-off text`).toEqual([])
}

test('marker language (30% longer, marked): 0 unmarked strings and 0 cut-off text on every screen', async ({ page, isMobile }, info) => {
  test.skip(info.project.name !== 'chrome' && info.project.name !== 'phone-webkit', 'chrome and the phone cover the layouts')
  const L = '?lang=en-XA'
  await page.goto('/login' + L)
  await check(page, 'login'); await shot(page, `${info.project.name}-3-xa-login`)
  await page.goto('/signup' + L)
  await check(page, 'sign up')
  await page.locator('form button[aria-expanded]').click()    // the region chooser open
  await check(page, 'sign up, region list'); await shot(page, `${info.project.name}-3-xa-signup`)
  await page.goto('/reset' + L)
  await check(page, 'reset')
  await page.goto('/reset/new?token_hash=old&type=recovery')
  await expect(page.locator('h2')).toContainText('[[')
  await check(page, 'reset link expired')
  await page.goto('/no-such-page')
  await check(page, 'not found')
  // a whole sign-up in the marker language, into the workspace
  const email = uniqueEmail('xa')
  await page.goto('/signup')
  await fillSignUpMarked(page, email)
  await page.locator('form button[type="submit"]').click()
  await expect(page).toHaveURL(/\/check-email$/)
  await check(page, 'check email')
  await page.goto(await outboxLink(email, 'signup'))
  await expect(page.getByTestId('empty-workspace')).toBeVisible()
  await page.waitForTimeout(2500)
  await check(page, 'workspace'); await shot(page, `${info.project.name}-3-xa-workspace`)
  await page.getByTestId('empty-workspace').locator('[data-k-more]').click()   // the details behind More
  await check(page, 'workspace, more')
  if (!isMobile) {
    await page.getByTestId('overview-lamp').click()              // the lamp's tiles
    await page.getByTestId('orb-mode-toggle').click()            // the modes menu
    await check(page, 'workspace, lamp and modes open')
    await page.mouse.click(300, 600)                             // a click outside closes the menu, as before
    await page.goto('/chat')
    await expect(page.locator('[data-hud="root"][data-mode="chat"]')).toBeVisible()
    await page.getByTestId('chat-input').fill(TYPED)
    await page.getByTestId('chat-send').click()
    await expect(page.locator('[data-hud="msg-error"]')).toBeVisible()
    await check(page, 'chat mode'); await shot(page, `${info.project.name}-3-xa-chat`)
    await page.getByTestId('chat-camera').click()                // not connected yet: said in the app's words
    await page.getByTestId('chat-folder').click()
    await check(page, 'chat mode, camera and folder notices')
    await page.getByTestId('chat-model').click()                 // the quick select
    await expect(page.getByTestId('chat-model-popover')).toBeVisible()
    await check(page, 'chat mode, model box', NAMES); await shot(page, `${info.project.name}-3-xa-model`)
    await page.keyboard.press('Escape')
    await page.goto('/')
    await page.waitForFunction(() => window.__kalmexHud)
    await page.evaluate(() => window.__kalmexHud.setActivity({ state: 'thinking' }))
    await check(page, 'workspace, thinking')
  }
})

async function fillSignUpMarked(page, email) {
  // the same form, found by its field names (labels are in the marker language now)
  await page.locator('input[name="name"]').fill(DATA.name)
  await page.locator('input[name="business"]').fill(DATA.business)
  await page.locator('input[name="email"]').fill(email)
  await page.locator('input[name="password"]').fill('correct horse 1')
}

test('right-to-left language: the page, the sign-in screens and the HUD mirror', async ({ page, isMobile }, info) => {
  test.skip(info.project.name === 'firefox', 'chrome and webkit cover right to left')
  await page.goto('/signup?lang=ar-XB')
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  // sign-up: the lead column sits on the right, the form panel on the left
  if (!isMobile) {
    const [lead, panel] = await page.evaluate(() => [...document.querySelector('.k-grid-2').children].map((c) => c.getBoundingClientRect().x))
    expect(lead, 'the first column starts on the right').toBeGreaterThan(panel)
  }
  await shot(page, `${info.project.name}-3-rtl-signup`)
  const email = uniqueEmail('rtl')
  await fillSignUpMarked(page, email)
  await page.locator('form button[type="submit"]').click()
  await expect(page).toHaveURL(/\/check-email$/)
  await page.goto(await outboxLink(email, 'signup'))
  await expect(page.getByTestId('empty-workspace')).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await page.waitForTimeout(1500)
  if (!isMobile) {
    const box = await page.evaluate(() => {
      const r = (s) => document.querySelector(s).getBoundingClientRect()
      return { W: innerWidth, lamp: r('[data-hud="lamp"]'), modes: r('[data-testid="orb-mode-toggle"]'), logout: r('[data-testid="logout-btn"]'), empty: r('[data-testid="empty-workspace"]') }
    })
    expect(box.lamp.right, 'the lamp hangs from the right').toBeGreaterThan(box.W - 2)
    expect(box.modes.left, 'the corner controls sit bottom-left').toBeLessThan(80)
    expect(box.logout.left, 'log out sits top-left').toBeLessThan(80)
    expect(box.empty.left, 'the workspace window sits top-left').toBeLessThan(40)
    // every word is the right-to-left language's, counted words too (the work button: plural forms)
    const work = await page.getByTestId('work-launcher').getAttribute('aria-label')
    expect(work, 'the work button label is translated').toContain('[[')
    await check(page, 'right to left, workspace')
    await shot(page, `${info.project.name}-3-rtl-workspace`)
    await page.goto('/chat')
    await page.waitForTimeout(900)
    const orb = await page.evaluate(() => { const r = document.querySelector('[data-orb-ring]').getBoundingClientRect(); return r.x + r.width / 2 })
    expect(orb, 'in chat the orb docks to the upper left').toBeLessThan(720)
    await shot(page, `${info.project.name}-3-rtl-chat`)
  } else {
    await shot(page, `${info.project.name}-3-rtl-workspace`)
  }
})

test('dates, numbers and money follow the country: US, Germany and Israel (3 of 3)', async ({ page }, info) => {
  test.skip(info.project.name !== 'chrome' && info.project.name !== 'webkit', 'chrome and webkit check the formats')
  const want = {
    US: ['Set up for United States', 'dates like 10/22/2026', 'numbers like 1,234,567.89', 'money like $1,234.50'],
    DE: ['Set up for Germany', 'dates like 22.10.2026', 'numbers like 1.234.567,89', 'money like 1.234,50 €'],
    IL: ['Set up for Israel', 'dates like 22.10.2026', 'numbers like 1,234,567.89', 'money like 1,234.50 ₪']
  }
  const clean = (s) => s.replace(new RegExp('[' + String.fromCharCode(0x200e, 0x200f) + ']', 'g'), '').replace(new RegExp('[' + String.fromCharCode(0xa0, 0x202f) + ']', 'g'), ' ')
  let passed = 0
  for (const [country, parts] of Object.entries(want)) {
    await page.context().clearCookies()
    await page.evaluate(() => { try { localStorage.clear() } catch { /* fresh page */ } }).catch(() => {})
    await newPerson(page, { country })
    await page.getByTestId('empty-workspace').locator('[data-k-more]').click()   // the formats wait behind More
    const text = clean(await page.getByTestId('empty-workspace').innerText())
    for (const p of parts) expect(text, `${country}`).toContain(p)
    await shot(page, `${info.project.name}-3-formats-${country}`)
    passed++
    await page.getByRole('button', { name: /log out/i }).first().click()
  }
  expect(passed).toBe(3)
})
