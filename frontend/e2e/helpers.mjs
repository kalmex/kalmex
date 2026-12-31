// Shared steps for the end-to-end tests.
import { expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

export const APP = `http://localhost:${process.env.E2E_APP_PORT || 5180}`
export const AUTH = `http://127.0.0.1:${process.env.E2E_AUTH_PORT || 54400}`
export const SHOTS = join(dirname(fileURLToPath(import.meta.url)), '..', 'test-results', 'e2e', 'shots')
mkdirSync(SHOTS, { recursive: true })

let n = 0
export const uniqueEmail = (tag = 'person') => `${tag}.${Date.now()}.${n++}@example.com`
export const PASSWORD = 'correct horse 1'

/** Every console error and uncaught page error, for "0 console errors". */
export function watchConsole(page) {
  const errors = []
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`console: ${m.text()}`) })
  page.on('pageerror', (e) => errors.push(`page: ${e.message}`))
  return errors
}

/** The newest mail of a type the stand-in "sent" to this address. */
export async function outboxLink(email, type = 'signup') {
  for (let i = 0; i < 40; i++) {
    const mails = await (await fetch(`${AUTH}/__dev/outbox?email=${encodeURIComponent(email)}`)).json()
    const mail = mails.filter((m) => m.type === type).at(-1)
    if (mail) return mail.link
    await new Promise((r) => setTimeout(r, 150))
  }
  throw new Error(`no ${type} mail for ${email}`)
}

export async function expireLinks(email, type) {
  await fetch(`${AUTH}/__dev/expire`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ email, type }) })
}

/** Fill the sign-up form. */
export async function fillSignUp(page, { name = 'Dana Test', business = 'Test Studio', email, password = PASSWORD } = {}) {
  await page.getByLabel('Your name').fill(name)
  await page.getByLabel('Business name').fill(business)
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password', { exact: true }).fill(password)
}

/** What shows that the main screen is there: the open business in the Overview panel, on a phone the menu it is in. */
export const home = (page) => page.getByTestId('business-switcher').or(page.getByTestId('deck-menu-btn')).first()

/** Inside the business: a new one without an AI key is asked for its AI first, and "Set up later" under the choices leads on. */
export async function inside(page) {
  const later = page.locator('[data-testid="setup-provider"] ~ * button')
  await expect(later.or(home(page)).first()).toBeVisible({ timeout: 40_000 })
  if (await later.waitFor({ timeout: 2500 }).then(() => true, () => false)) await later.click()
  await expect(home(page)).toBeVisible({ timeout: 40_000 })
}

/** The welcome of a new person: it comes once, after the entrance check of the main screen has had its turn. */
export async function welcome(page) {
  const card = page.locator('[data-k-id="workspace"]')
  await expect(card).toBeVisible({ timeout: 40_000 })
  await expect(card.locator('[data-region-notice]')).toBeVisible()
  return card
}

/** The Businesses window, opened where the open business stands. */
export async function businesses(page, name = '') {
  await expect(home(page)).toBeVisible({ timeout: 30_000 })
  const menu = page.getByTestId('deck-menu-btn'), row = page.getByTestId('business-switcher')
  if (await menu.isVisible()) await menu.click()
  await expect(row).toContainText(name)
  await row.click()
  const list = page.getByTestId('businesses-window')
  await expect(list).toBeVisible()
  return list
}

/** Log out: the corner of the computer's main screen, on a phone the Businesses window. */
export async function logOut(page) {
  if (await page.getByTestId('deck-menu-btn').isVisible()) await businesses(page)
  await page.getByRole('button', { name: 'Log out' }).click()
}

/** A new person, signed up and confirmed, on their main screen (on a phone the welcome lies over it: read and closed). */
export async function newPerson(page, opts = {}) {
  const email = opts.email || uniqueEmail()
  await page.goto('/signup')
  await fillSignUp(page, { ...opts, email })
  await page.locator('form button[type="submit"]').click()
  await expect(page).toHaveURL(/\/check-email$/)
  await page.goto(await outboxLink(email, 'signup'))
  await expect(page).toHaveURL(new RegExp(`${APP}/(\\?.*)?$`))
  // the HUD loads its orb and waves after sign-in; Playwright's WebKit on Windows draws WebGL in software, so allow it time
  await inside(page)
  if (await page.getByTestId('deck-menu-btn').isVisible()) await (await welcome(page)).getByRole('button', { name: 'Got it' }).click()
  return email
}

/** A page counts as blank when nothing readable is on it. */
export async function expectNotBlank(page) {
  const text = await page.evaluate(() => document.body.innerText.trim())
  expect(text.length, 'something readable on the page').toBeGreaterThan(10)
}

export const shot = (page, name) => page.screenshot({ path: join(SHOTS, `${name}.png`) })
