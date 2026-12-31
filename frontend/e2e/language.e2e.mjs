// Test 3: every word from a translation file. The marker test language (en-XA: every string 30% or
// more longer and wrapped in [[ ]]) on every screen: 0 unmarked strings, 0 cut-off text. Then the
// right-to-left test language (ar-XB): the layout mirrors. (Dates, numbers and money: src/shell/shell.test.mjs.)
import { test, expect } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { uniqueEmail, outboxLink, inside, welcome, shot } from './helpers.mjs'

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

// what the models window lists comes from the server: the companies, the models and what each is good for
const MODELS = JSON.parse(readFileSync(new URL('../test-fixtures/model-views.json', import.meta.url), 'utf8')).empty.models
const NAMES = ['Anthropic', 'OpenAI', 'Google', ...MODELS.flatMap((m) => [m.label, m.good_for])]

async function check(page, label, names = []) {
  await page.waitForTimeout(400)
  // the product's name and a language's own name are the same in every language
  const words = await unmarked(page, [DATA.name, DATA.business, 'Dana', 'Kalmex', 'KALMEX', 'English', TYPED, ...names])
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
  await shot(page, `${info.project.name}-3-xa-signup`)
  await page.goto('/reset' + L)
  await check(page, 'reset')
  await page.goto('/reset/new?token_hash=old&type=recovery')
  await expect(page.getByRole('heading')).toContainText('[[')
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
  await expect(page.getByTestId('setup-provider')).toBeVisible()
  await check(page, 'first setup'); await shot(page, `${info.project.name}-3-xa-setup`)
  await inside(page)
  const card = await welcome(page)
  await page.waitForTimeout(2500)
  await check(page, 'main screen'); await shot(page, `${info.project.name}-3-xa-main`)
  if (isMobile) return
  await card.locator('[data-k-more]').click()                  // the details behind More
  await check(page, 'main screen, more')
  await page.getByTestId('orb-mode-toggle').click()
  await check(page, 'modes menu')
  await page.getByTestId('mode-brain').click()
  await expect(page.getByTestId('models-window')).toBeVisible()
  await check(page, 'AI models', NAMES); await shot(page, `${info.project.name}-3-xa-models`)
  await page.goto('/chat')
  await page.getByTestId('chat2-input').fill(TYPED)
  await page.getByTestId('chat2-send').click()
  await expect(page.getByTestId('chat2-failed')).toBeVisible()  // no AI key: said in the app's words
  await check(page, 'chat'); await shot(page, `${info.project.name}-3-xa-chat`)
  await page.goto('/')
  await page.waitForFunction(() => window.__kalmexHud)
  await page.evaluate(() => window.__kalmexHud.setActivity({ state: 'thinking' }))
  await check(page, 'main screen, thinking')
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
  // sign-up: the language stands in the left corner, and a field's name starts at the field's right edge
  if (!isMobile) {
    const box = await page.evaluate(() => {
      const field = document.querySelector('input[name="name"]'), range = document.createRange()
      range.selectNodeContents(field.closest('[data-orb-fields] > *').querySelector('.k-label'))
      return { language: document.querySelector('[data-language-choice]').getBoundingClientRect().right,
        name: range.getBoundingClientRect().right, field: field.getBoundingClientRect().right }
    })
    expect(box.language, 'the language sits top-left').toBeLessThan(720)
    expect(Math.abs(box.name - box.field), 'the name of a field starts on the right').toBeLessThan(24)
  }
  await shot(page, `${info.project.name}-3-rtl-signup`)
  const email = uniqueEmail('rtl')
  await fillSignUpMarked(page, email)
  await page.locator('form button[type="submit"]').click()
  await expect(page).toHaveURL(/\/check-email$/)
  await page.goto(await outboxLink(email, 'signup'))
  await inside(page)
  await welcome(page)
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
    expect(box.empty.left, 'the welcome sits top-left').toBeLessThan(40)
    // every word is the right-to-left language's, counted words too (the work button: plural forms)
    const work = await page.getByTestId('work-launcher').getAttribute('aria-label')
    expect(work, 'the work button label is translated').toContain('[[')
    await check(page, 'right to left, main screen')
    await shot(page, `${info.project.name}-3-rtl-main`)
    await page.goto('/chat')
    await page.waitForTimeout(900)
    const orb = await page.evaluate(() => { const r = document.querySelector('[data-orb-ring]').getBoundingClientRect(); return r.x + r.width / 2 })
    expect(orb, 'in chat the orb docks to the upper left').toBeLessThan(720)
    await shot(page, `${info.project.name}-3-rtl-chat`)
  } else {
    await shot(page, `${info.project.name}-3-rtl-main`)
  }
})
