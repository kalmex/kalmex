// Test 6: the HUD is the current product's, whole. The window column (no window covers another or the
// HUD), the chat composer's camera, folder
// and model choice (honestly "not connected" while nothing is behind them), every modes-menu item that
// is not the owner's own, waves (remembered), and the two-sided wake toolbar.
import { test, expect } from '@playwright/test'
import { newPerson, watchConsole, shot } from './helpers.mjs'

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

const PARTS = ['[data-hud="work-window"]', '[data-testid="empty-workspace"]', '[data-hud="lamp"]', '[data-orb-ring]', '.orb-status-bar',
  '[data-testid="logout-btn"]', '[data-testid="chat-menu-btn"]', '[data-testid="work-launcher"]', '[data-testid="orb-mode-toggle"]',
  '[data-testid="business-switcher"]']

test('windows never cover each other or the HUD, with everything open', async ({ page }, info) => {
  const errors = watchConsole(page)
  await newPerson(page)
  await page.waitForFunction(() => window.__kalmexHud)
  // everything that opens: the work center, the workspace's More, the lamp's tiles, then the wake toolbar
  await page.getByTestId('work-launcher').click()
  await expect(page.locator('[data-hud="work-window"]')).toBeVisible()
  await page.getByTestId('empty-workspace').locator('[data-k-more]').click()
  await expect(page.getByTestId('empty-workspace').getByText(/Nothing here yet/)).toBeAttached()
  await page.getByTestId('overview-lamp').click()
  await expect(page.getByTestId('overview-lamp')).toHaveAttribute('aria-expanded', 'true')
  for (const size of [{ width: 1440, height: 900 }, { width: 1280, height: 720 }, { width: 1100, height: 700 }]) {
    await page.setViewportSize(size)
    await page.waitForTimeout(500)
    await page.evaluate(() => document.activeElement?.blur())
    await page.waitForTimeout(800)
    const all = [...PARTS]
    const r = await box(page, all)
    for (const p of all) expect(r[p], `${size.width}x${size.height}: ${p} on screen`).not.toBeNull()
    // no window covers another window or any HUD part (the HUD's own parts sit as in the current product:
    // the toolbar's pills flank the status bar, the open lamp's box reaches across)
    const WINDOWS = PARTS.slice(0, 2)
    const pairs = [[WINDOWS[0], WINDOWS[1]], ...WINDOWS.flatMap((w) => PARTS.slice(2).map((x) => [w, x]))]
    for (const [a, b] of pairs) expect(covers(r[a], r[b]), `${size.width}x${size.height}: ${a} covers ${b}`).toBe(false)
    for (const p of all) expect(r[p].bottom, `${size.width}x${size.height}: ${p} inside the screen`).toBeLessThanOrEqual(size.height)
    // a window cut short by the column scrolls inside: its main action is still there to reach
    const start = page.getByTestId('empty-workspace').getByRole('button', { name: 'Start a conversation' })
    await start.scrollIntoViewIfNeeded()
    await expect(start).toBeInViewport()
    const b = await start.boundingBox()
    expect(b.y + b.height, `${size.width}x${size.height}: the main action stays above the corner controls`).toBeLessThanOrEqual(r['[data-testid="work-launcher"]'].top)
    if (size.width === 1100) await shot(page, `${info.project.name}-6-windows-1100-all-open`)
  }
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.waitForTimeout(400)
  await shot(page, `${info.project.name}-6-windows`)
  expect(errors, 'console errors').toEqual([])
})

test('the chat composer keeps camera, folder and model choice, and says plainly what is not connected', async ({ page }, info) => {
  await newPerson(page)
  await page.goto('/chat')
  await expect(page.locator('[data-hud="root"][data-mode="chat"]')).toBeVisible()
  const order = await page.evaluate(() => ['chat-camera', 'chat-attach', 'chat-folder', 'chat-input', 'chat-model', 'chat-send']
    .map((id) => document.querySelector(`[data-testid="${id}"]`)?.getBoundingClientRect().left ?? null))
  expect(order.every((x) => x !== null), 'camera, attach, folder, text, model and send are all there').toBe(true)
  expect([...order].sort((a, b) => a - b), 'in the copied order').toEqual(order)
  await page.getByTestId('chat-camera').click()
  await expect(page.locator('.k-toast')).toContainText('The camera is not connected yet')
  // the notice rises above the composer: it never hides what the person is typing
  const r = await box(page, ['.k-toast.is-on', '[data-testid="chat-input"]', '[data-testid="chat-send"]'])
  expect(r['.k-toast.is-on'].bottom).toBeLessThanOrEqual(Math.min(r['[data-testid="chat-input"]'].top, r['[data-testid="chat-send"]'].top))
  await page.getByTestId('chat-folder').click()
  await expect(page.locator('.k-toast')).toContainText('Working folders are not connected yet')
  // the quick select: this chat's models from GET /models, and All models
  await page.getByTestId('chat-model').click()
  const model = page.getByTestId('chat-model-popover')
  await expect(model).toBeVisible()
  await expect(model).toContainText('Replies')
  await shot(page, `${info.project.name}-6-model`)
  await page.keyboard.press('Escape')
  await expect(model).toHaveCount(0)
  await expect(page.getByTestId('chat-model')).toBeFocused()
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

test('the main screen has no big bottom buttons: chat opens from the small icon row', async ({ page }) => {
  await newPerson(page)
  await page.waitForFunction(() => window.__kalmexHud)
  await page.evaluate(() => document.activeElement?.blur())
  await page.keyboard.press('Space')
  await page.waitForTimeout(400)
  await expect(page.locator('[data-hud="toolbar"], [data-hud="toolbar-language"]')).toHaveCount(0)
  await page.getByTestId('chat-menu-btn').click()
  await expect(page.getByTestId('chat2-input')).toBeFocused()
  await expect(page.getByTestId('chat2-input')).toHaveValue('')
  await expect(page.getByTestId('chat2-request')).toHaveCount(0)
  await expect(page.locator('[data-hud="root"][data-mode="chat"]')).toBeVisible()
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
