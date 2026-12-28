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

/** Fill and send the sign-up form. country: a code whose name is picked from the region list. */
export async function fillSignUp(page, { name = 'Dana Test', business = 'Test Studio', email, password = PASSWORD, country } = {}) {
  await page.getByLabel('Your name').fill(name)
  await page.getByLabel('Business name').fill(business)
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password', { exact: true }).fill(password)
  if (country) {
    await page.getByRole('button', { name: 'Change country' }).click()
    const label = new Intl.DisplayNames(['en'], { type: 'region' }).of(country)
    await page.getByRole('group', { name: 'Where is your business?' }).getByRole('button', { name: label, exact: true }).click()
  }
}

/** Inside the business: a new one without an AI key is asked for its AI first, and "Set up later" leads on. */
export async function inside(page) {
  const later = page.getByRole('button', { name: 'Set up later', exact: true }), home = page.getByTestId('business-switcher').first()
  await expect(later.or(home).first()).toBeVisible({ timeout: 40_000 })
  if (await later.waitFor({ timeout: 2500 }).then(() => true, () => false)) await later.click()
  await expect(home).toBeVisible({ timeout: 40_000 })
}

/** A new person, signed up and confirmed, in their empty workspace. */
export async function newPerson(page, opts = {}) {
  const email = opts.email || uniqueEmail()
  await page.goto('/signup' + (opts.lang ? `?lang=${opts.lang}` : ''))
  await fillSignUp(page, { ...opts, email })
  await page.locator('form button[type="submit"]').click()
  await expect(page).toHaveURL(/\/check-email$/)
  await page.goto(await outboxLink(email, 'signup'))
  await expect(page).toHaveURL(new RegExp(`${APP}/(\\?.*)?$`))
  // the HUD loads its orb and waves after sign-in; Playwright's WebKit on Windows draws WebGL in software, so allow it time
  await inside(page)
  return email
}

/** A page counts as blank when nothing readable is on it. */
export async function expectNotBlank(page) {
  const text = await page.evaluate(() => document.body.innerText.trim())
  expect(text.length, 'something readable on the page').toBeGreaterThan(10)
}

export const shot = (page, name) => page.screenshot({ path: join(SHOTS, `${name}.png`) })
