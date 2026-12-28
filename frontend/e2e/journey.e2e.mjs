// Test 1: a new person signs up, confirms the email and lands in an empty workspace, with 0 console
// errors, in Chrome, Firefox, WebKit (Safari's engine) and WebKit at phone width.
import { test, expect } from '@playwright/test'
import { watchConsole, uniqueEmail, fillSignUp, outboxLink, shot, APP } from './helpers.mjs'

test('new person: sign up, confirm the email, land in an empty workspace, 0 console errors', async ({ page, isMobile }, info) => {
  const errors = watchConsole(page)
  const email = uniqueEmail(info.project.name)

  await page.goto('/')
  await expect(page).toHaveURL(/\/login$/)                       // the workspace asks to log in first
  await page.getByRole('button', { name: 'Sign up' }).click()
  await expect(page).toHaveURL(/\/signup$/)
  await expect(page.getByRole('heading', { name: 'Create your workspace' })).toBeVisible()
  await shot(page, `${info.project.name}-1-signup`)

  await fillSignUp(page, { email })
  await page.getByRole('button', { name: 'Create workspace' }).click()
  await expect(page).toHaveURL(/\/check-email$/)
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible()
  await expect(page.getByText(email)).toBeVisible()
  await shot(page, `${info.project.name}-2-check-email`)

  const link = await outboxLink(email, 'signup')
  await page.goto(link)
  await expect(page).toHaveURL(`${APP}/`)                         // the link is used up and out of the address
  const ws = page.getByTestId('empty-workspace')
  // the HUD loads its orb and waves after sign-in; Playwright's WebKit on Windows draws WebGL in software, so allow it time
  await expect(ws).toBeVisible({ timeout: 40_000 })
  // the workspace's name: on the window's label on a computer, the page title on a phone
  await expect(isMobile ? page.getByRole('heading', { name: 'Test Studio' }) : ws.getByText('Test Studio')).toBeVisible()
  // kept light: one short line and one clear action; the details wait behind More
  await expect(ws.getByText('Your workspace is ready. Talk to Kalmex to begin.')).toBeVisible()
  if (!isMobile) await expect(ws.getByRole('button', { name: 'Start a conversation' })).toBeVisible()
  await expect(ws.getByText(/Nothing here yet/)).toBeHidden()
  await ws.getByRole('button', { name: 'More about Test Studio' }).click()
  await expect(ws.getByText(/Nothing here yet/)).toBeVisible()
  await expect(page.getByRole('status').filter({ hasText: 'Email confirmed' })).toBeAttached()

  if (isMobile) {
    await expect(page.getByRole('button', { name: 'Log out' })).toBeVisible()
    const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)
    expect(wide, 'no sideways scrolling on the phone').toBe(false)
  } else {
    await expect(page.locator('[data-hud="root"][data-mode="main"]')).toBeVisible()
    await expect(page.locator('[data-orb-ring]')).toBeVisible()
    await expect(page.locator('[data-hud="state-label"]')).toHaveText('STANDBY')
    await expect(page.locator('[data-hud="greeting"]')).toContainText('Dana')
  }
  await page.waitForTimeout(3000)                                  // the orb, fonts and waves finish loading
  await shot(page, `${info.project.name}-3-workspace`)
  expect(errors, 'console errors').toEqual([])
})
