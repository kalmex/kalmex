// S10.33 point 8: two presses to an AI key from anywhere, and one window for keys and models.
// Against scripts/selfhost-standin.mjs, never a real AI. Run: npx playwright test -c playwright.selfhost.config.mjs
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'

const PICS = process.env.SH_PICS || '../../../checks/any-provider/pics'
mkdirSync(PICS, { recursive: true })
let n = 0
const dev = (request, body) => request.post('/__dev/set', { data: body })

async function signUp(page, request) {
  const email = `one.${Date.now()}.${n++}@example.com`
  await page.goto('/signup')
  await page.getByLabel('Your name').fill('Dana Test')
  await page.getByLabel('Business name').fill('Test Studio')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password', { exact: true }).fill('correct horse 1')
  await page.locator('form button[type="submit"]').click()
  await page.waitForURL(/check-email/)
  let link
  for (let i = 0; i < 40 && !link; i++) {
    const mails = await (await request.get(`/__dev/outbox?email=${encodeURIComponent(email)}`)).json()
    link = mails.filter((m) => m.type === 'signup').at(-1)?.link
    if (!link) await page.waitForTimeout(150)
  }
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ''))
}

/** A counter of presses: every click of a walk goes through it, so the count is read, not claimed. */
const presses = () => {
  const log = []
  return { log, press: async (locator, why) => { log.push(why); await locator.click() } }
}
async function openBusinessMenu(page) {
  await page.getByRole('button', { name: 'Got it' }).click({ timeout: 3000 }).catch(() => {})
  if (page.viewportSize().width < 720) {
    await page.waitForTimeout(6000)
    await page.getByRole('button', { name: 'Menu', exact: true }).first().click()
    await page.locator('button:has-text("Test Studio")').first().click({ force: true })
  } else await page.getByTestId('business-switcher').click()
  // the places stand in categories that open in the same window
  for (const id of ['settings']) if (await page.locator(`[data-places=${id}]`).getAttribute('data-open') === 'false') await page.locator(`[data-places=${id}] > button`).click()
}

for (const [w, size] of Object.entries({ 1440: [1440, 900], 390: [390, 844] })) {
  test(`with no key, every way reaches the key field in at most two presses (${w})`, async ({ page, request }) => {
    await page.setViewportSize({ width: size[0], height: size[1] })
    const errors = []; page.on('pageerror', (e) => errors.push(e.message))
    await dev(request, { keys: [], health: {}, local: { server: 'none', saved: false, mode: 'none' } })
    await signUp(page, request)
    await page.getByRole('button', { name: 'Set up later' }).click({ timeout: 40_000 })     // the first key step is shown to the owner
    await page.getByRole('button', { name: 'Got it' }).click({ timeout: 8000 }).catch(() => {})     // the welcome card is not a press of the walk
    const field = page.getByTestId('models-window').locator('[data-ai-row=anthropic]')      // the window with the keys
    const counts = {}

    // 1. the main screen: the model button says what repairs it
    let c = presses()
    await expect(page.getByTestId('ai-line')).toBeVisible({ timeout: 30_000 })
    await page.screenshot({ path: `${PICS}/e2e-onewindow-empty-main-${w}.png` })
    await c.press(page.getByTestId('ai-line').getByRole('button', { name: 'Add AI key' }), 'Add AI key')
    await expect(field).toBeVisible(); counts.main = c.log.length

    // 2. the chat
    await page.goto('/chat'); c = presses()
    await c.press(page.getByTestId('chat-add-key-button'), 'Add AI key')
    await expect(field).toBeVisible(); counts.chat = c.log.length

    // 3. the failed answer
    await page.goto('/chat'); c = presses()
    await page.getByRole('textbox').first().fill('Hello there'); await page.keyboard.press('Enter')
    await c.press(page.getByTestId('chat2-add-key'), 'Add a key')
    await expect(field).toBeVisible(); counts.failedAnswer = c.log.length

    // 4. the AI models window and 5. Settings
    await page.goto('/'); await openBusinessMenu(page)
    await page.getByRole('button', { name: 'AI models', exact: true }).click()          // opening the window is not a press of the walk
    await page.getByTestId('models-window').waitFor()
    await page.screenshot({ path: `${PICS}/e2e-onewindow-window-empty-${w}.png` })
    c = presses()
    await c.press(page.locator('[data-ai-row=anthropic]').getByRole('button', { name: 'Add key' }), 'Add key')
    await expect(page.getByTestId('key-dialog')).toBeVisible(); counts.models = c.log.length
    await page.goto('/'); await openBusinessMenu(page)
    await page.getByRole('button', { name: 'Settings', exact: true }).click()
    c = presses()
    await expect(page.getByRole('button', { name: 'AI keys', exact: true })).toHaveCount(0)   // the separate window is gone
    await c.press(page.getByRole('button', { name: 'AI models and keys' }), 'AI models and keys')
    await page.getByTestId('models-window').waitFor()
    await c.press(page.locator('[data-ai-row=anthropic]').getByRole('button', { name: 'Add key' }), 'Add key')
    await expect(page.getByTestId('key-dialog')).toBeVisible(); counts.settings = c.log.length

    for (const [way, count] of Object.entries(counts)) expect(count, way).toBeLessThanOrEqual(2)
    console.log(`presses at ${w}:`, JSON.stringify(counts))
    expect(errors).toEqual([])
  })

  test(`the window with one key: key line, Replace key, Remove key, which model does what (${w})`, async ({ page, request }) => {
    await page.setViewportSize({ width: size[0], height: size[1] })
    const errors = []; page.on('pageerror', (e) => errors.push(e.message))
    await dev(request, { keys: ['ANTHROPIC_API_KEY'], health: {}, local: { server: 'none', saved: false, mode: 'none' } })
    await signUp(page, request)
    await openBusinessMenu(page)
    await page.getByRole('button', { name: 'AI models', exact: true }).click()
    await page.getByTestId('models-window').waitFor()
    await page.locator('[data-ai-row=anthropic]').getByRole('button', { name: 'Key', exact: true }).click()
    await expect(page.locator('[data-key-line]')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Replace key' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Remove key' })).toBeVisible()
    await page.screenshot({ path: `${PICS}/e2e-onewindow-one-key-${w}.png` })
    await page.getByRole('button', { name: 'Replace key' }).click()
    await expect(page.getByTestId('key-dialog')).toBeVisible()
    await page.screenshot({ path: `${PICS}/e2e-onewindow-replace-${w}.png` })
    expect(errors).toEqual([])
  })
}
