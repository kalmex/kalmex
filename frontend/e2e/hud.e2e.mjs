// Test 6: the HUD of a computer. The welcome of a new person covers nothing of it, the modes menu remembers the waves,
// and the command deck opens from the Overview panel and closes back to the orb.
import { test, expect } from '@playwright/test'
import { newPerson, welcome, watchConsole, shot } from './helpers.mjs'

test.beforeEach(async ({}, info) => {
  test.skip(info.project.name === 'phone-webkit', 'the HUD is the computer screen; the phone has its own page')
})

const box = (page, sels) => page.evaluate((sels) => Object.fromEntries(sels.map((s) => {
  const e = document.querySelector(s)
  if (!e) return [s, null]
  const r = e.getBoundingClientRect()
  return [s, { left: r.left, top: r.top, right: r.right, bottom: r.bottom }]
})), sels)
const covers = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5

const PARTS = ['[data-hud="lamp"]', '[data-orb-ring]', '.orb-status-bar', '[data-testid="language-btn"]', '[data-testid="logout-btn"]',
  '[data-testid="chat-menu-btn"]', '[data-testid="work-launcher"]', '[data-testid="orb-mode-toggle"]']
const WELCOME = '[data-testid="empty-workspace"]'

test('the welcome of a new person covers no part of the HUD, and its main action can always be reached', async ({ page }, info) => {
  const errors = watchConsole(page)
  await newPerson(page)
  const card = await welcome(page)
  await card.locator('[data-k-more]').click()
  await expect(card.getByText(/Nothing here yet/)).toBeVisible()
  for (const size of [{ width: 1440, height: 900 }, { width: 1280, height: 720 }, { width: 1100, height: 700 }]) {
    const at = `${size.width}x${size.height}`
    await page.setViewportSize(size)
    await page.waitForTimeout(1300)
    const r = await box(page, [WELCOME, ...PARTS])
    for (const p of [WELCOME, ...PARTS]) {
      expect(r[p], `${at}: ${p} on screen`).not.toBeNull()
      expect(r[p].bottom, `${at}: ${p} inside the screen`).toBeLessThanOrEqual(size.height)
    }
    for (const p of PARTS) expect(covers(r[WELCOME], r[p]), `${at}: the welcome covers ${p}`).toBe(false)
    // a window cut short by its column scrolls inside: its main action is still there to reach
    const start = card.getByRole('button', { name: 'Start a conversation' })
    await start.scrollIntoViewIfNeeded()
    await expect(start).toBeInViewport()
    const b = await start.boundingBox()
    expect(b.y + b.height, `${at}: the main action stays above the corner controls`).toBeLessThanOrEqual(r['[data-testid="work-launcher"]'].top)
    await shot(page, `${info.project.name}-6-welcome-${size.width}`)
  }
  expect(errors, 'console errors').toEqual([])
})

test('the modes menu remembers waves', async ({ page }, info) => {
  await newPerson(page)
  await page.getByTestId('orb-mode-toggle').click()
  const menu = page.locator('[data-hud="modes-menu"]')
  for (const id of ['mode-brain', 'mode-waves']) await expect(menu.getByTestId(id)).toBeVisible()
  await expect(menu.locator('button')).toHaveCount(2)
  await expect(menu.getByTestId('mode-waves')).toHaveAttribute('aria-current', 'true')
  await menu.getByTestId('mode-waves').click()
  await expect(menu.getByTestId('mode-waves')).not.toHaveAttribute('aria-current', 'true')
  await page.mouse.click(300, 600)                                           // a click outside closes it, as before
  await expect(menu).toHaveCount(0)
  await page.waitForTimeout(800)
  await shot(page, `${info.project.name}-6-waves-off`)
  await page.reload()
  await page.getByTestId('orb-mode-toggle').click()
  await expect(menu.getByTestId('mode-waves')).not.toHaveAttribute('aria-current', 'true')
  // the main brain row opens the same model box as the composer's button
  await menu.getByTestId('mode-brain').click()
  await expect(page.getByTestId('models-window')).toBeVisible()
  await page.keyboard.press('Escape')
})

test('the orb is the main screen; the command deck is opened from the Overview tile', async ({ page }) => {
  await newPerson(page)
  await expect(page.locator('[data-hud="root"]')).toHaveAttribute('data-mode', 'main')
  for (const id of ['tile-deck', 'chat-menu-btn']) await expect(page.getByTestId(id)).toBeVisible()
  for (const id of ['tile-chat', 'open-deck-btn']) await expect(page.getByTestId(id)).toHaveCount(0)
  // The Overview tile; the X, Escape and the browser's Back go back; a reload stays on /deck
  await page.getByTestId('tile-deck').click()
  await expect(page).toHaveURL(/\/deck$/)
  await expect(page.getByRole('heading', { name: 'Command deck', level: 1 })).toBeVisible()
  await page.reload()
  await expect(page.getByTestId('saved-deck')).toBeVisible()
  await expect(page).toHaveURL(/\/deck$/)
  await page.locator('[data-k-id="deck"] [data-k-close]').click()
  await expect(page.locator('[data-hud="root"][data-mode="main"]')).toBeVisible()
  await page.getByTestId('tile-deck').click()
  await expect(page.getByTestId('saved-deck')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.locator('[data-hud="root"][data-mode="main"]')).toBeVisible()
  await page.getByTestId('tile-deck').click()
  await expect(page.getByTestId('saved-deck')).toBeVisible()
  await page.goBack()
  await expect(page.locator('[data-hud="root"][data-mode="main"]')).toBeVisible()
  // the chat from the deck: close lands on the main screen
  await page.getByTestId('tile-deck').click()
  await page.getByTestId('deck-chat').click()
  await expect(page.locator('[data-hud="root"][data-mode="chat"]')).toBeVisible()
  await page.getByTestId('chat-close').click()
  await expect(page.locator('[data-hud="root"][data-mode="main"]')).toBeVisible()
})

test('words typed right after New chat go out in the new chat, also while the page still looks for the last one', async ({ page }) => {
  await newPerson(page)
  await page.goto('/chat')
  await expect(page.getByTestId('chat2-input')).toBeVisible()
  await page.waitForTimeout(1500)
  // a slow server: the last chat is found before the new one is made
  const later = (ms) => async (route) => { await new Promise((done) => setTimeout(done, ms)); await route.continue().catch(() => {}) }
  await page.route('**/history/resume*', later(3000))
  let made
  await page.route('**/brain/v2/chats', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    await new Promise((done) => setTimeout(done, 5000))
    const answer = await route.fetch()
    made = (await answer.json()).conversation_id
    return route.fulfill({ response: answer })
  })
  const went = []
  page.on('request', (r) => { const chat = r.method() === 'POST' && r.url().match(/chats\/([^/]+)\/requests$/); if (chat) went.push(chat[1]) })
  await page.goto('/chat', { waitUntil: 'commit' })
  await page.getByRole('button', { name: 'Chat menu' }).click()
  await page.getByRole('button', { name: 'New chat', exact: true }).or(page.getByRole('menuitem', { name: 'New chat' })).first().click()
  await page.getByTestId('chat2-input').fill('hello from the new chat')
  await page.keyboard.press('Enter')
  await expect(page.locator('[data-k-exchange]').last()).toContainText('hello from the new chat', { timeout: 20_000 })
  await expect(page.getByTestId('chat2-input')).toHaveValue('')
  expect(went).toEqual([made])
})
