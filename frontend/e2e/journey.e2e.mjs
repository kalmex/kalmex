// Test 1: a new person signs up, confirms the email, puts the AI key off until later, is welcomed on the main
// screen and opens the chat, with 0 console errors, in Chrome, Firefox, WebKit (Safari's engine) and WebKit at phone width.
import { test, expect } from '@playwright/test'
import { watchConsole, uniqueEmail, fillSignUp, outboxLink, home, inside, welcome, shot, APP } from './helpers.mjs'

test('new person: sign up, confirm the email, the main screen with its welcome, the first chat, 0 console errors', async ({ page, isMobile }, info) => {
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
  await expect(page.getByRole('heading', { name: 'Choose your AI' })).toBeVisible()
  await shot(page, `${info.project.name}-3-first-setup`)
  await inside(page)
  await expect(page.getByRole('status').filter({ hasText: 'Email confirmed' })).toBeAttached()

  // the welcome: what the business is set up with, one clear action, the rest behind More
  const card = await welcome(page)
  await expect(card.locator('[data-region-notice]')).toContainText('Germany, EUR, week starts on Monday.')
  if (isMobile) {
    const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)
    expect(wide, 'no sideways scrolling on the phone').toBe(false)
  } else {
    await expect(card.getByText(/Nothing here yet/)).toBeHidden()
    await card.getByRole('button', { name: 'More about Test Studio' }).click()
    await expect(card.getByText(/Nothing here yet/)).toBeVisible()
    await expect(page.locator('[data-hud="root"][data-mode="main"]')).toBeVisible()
    await expect(page.locator('[data-orb-ring]')).toBeVisible()
    await expect(page.locator('[data-hud="state-label"]')).toHaveText('STANDBY')
    await expect(page.locator('[data-hud="greeting"]')).toContainText('Dana')
  }
  await page.waitForTimeout(3000)                                  // the orb, fonts and waves finish loading
  await shot(page, `${info.project.name}-4-main`)

  // the welcome's action opens an empty chat; it never comes back
  if (isMobile) {
    await card.getByRole('button', { name: 'Got it' }).click()
    await page.getByTestId('deck-chat').click()
  } else await card.getByRole('button', { name: 'Start a conversation' }).click()
  await expect(page).toHaveURL(`${APP}/chat`)
  await expect(page.getByTestId('chat2-input')).toHaveValue('')
  await expect(page.getByTestId('chat2-request')).toHaveCount(0)
  await page.goto('/')
  await expect(home(page)).toBeVisible()
  await page.waitForTimeout(1500)
  await expect(page.locator('[data-k-id="workspace"]')).toHaveCount(0)
  expect(errors, 'console errors').toEqual([])
})
