// S10.33 (ANY-PROVIDER): the key setup screen, the AI line on the main screen, "Add a key" in the chat's refusal, the waiting
// message sent once, two tabs, and the talk-only guide's answer. Against scripts/selfhost-standin.mjs, never a real AI.
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'

const PICS = process.env.SH_PICS || '../../../checks/any-provider/pics'
const SIZES = { 1440: [1440, 900], 1024: [1024, 768], 390: [390, 844] }
mkdirSync(PICS, { recursive: true })
let n = 0
const dev = (request, body) => request.post('/__dev/set', { data: body })

async function signUp(page, request) {
  const email = `e2e.${Date.now()}.${n++}@example.com`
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
const oneOrb = (page) => expect.poll(() => page.locator('canvas').count()).toBeLessThanOrEqual(1)

test.describe('the key setup of a self-hosted business', () => {
  test('sign-up shows the key screen beside one orb at three widths, a bad key says so, a good key opens Kalmex', async ({ page, request }) => {
    await dev(request, { keys: [], health: {}, local: { server: 'none', saved: false, mode: 'none' } })
    const errors = []; page.on('pageerror', (e) => errors.push(e.message))
    await signUp(page, request)
    const choices = page.getByTestId('setup-provider').getByRole('button')
    await expect(choices).toHaveCount(4, { timeout: 40_000 })
    for (const [w, size] of Object.entries(SIZES)) {
      await page.setViewportSize({ width: size[0], height: size[1] })
      await expect(choices.last()).toBeInViewport()
      await oneOrb(page)
      await page.screenshot({ path: `${PICS}/e2e-setup-empty-${w}.png` })
    }
    await page.setViewportSize({ width: 1440, height: 900 })
    // every page after the first has a way back to it (owner, 27 Dec: "how do i get to the first page")
    await page.locator('[data-provider=google]').click()
    await expect(page.getByLabel('API key')).toBeFocused()
    await page.getByTestId('setup-back').click()
    await page.locator('[data-provider=local]').click()
    await page.getByTestId('setup-back').click()
    await page.locator('[data-provider=anthropic]').click()
    await page.getByLabel('API key').fill('bad-key')
    await page.getByRole('button', { name: 'Save key' }).click()
    await expect(page.getByText(/rejected the key/i).first()).toBeVisible()
    await page.screenshot({ path: `${PICS}/e2e-setup-rejected-1440.png` })
    await page.getByLabel('API key').fill('good-key')
    await page.getByRole('button', { name: 'Save key' }).click()
    await page.getByRole('button', { name: 'Open Kalmex' }).click()
    await expect(page.getByTestId('ai-line')).toHaveCount(0)
    await oneOrb(page)
    expect(errors).toEqual([])
  })

  test('set up later: the main screen says what is missing, the chat refuses with Add a key, one key sends the waiting message once in two tabs', async ({ page, context, request }) => {
    await dev(request, { keys: [], health: {}, local: { server: 'none', saved: false, mode: 'none' } })
    await signUp(page, request)
    await page.getByRole('button', { name: 'Set up later' }).click({ timeout: 40_000 })
    await expect(page.getByTestId('ai-line')).toBeVisible()
    await page.screenshot({ path: `${PICS}/e2e-overview-nokey-1440.png` })
    await page.setViewportSize({ width: 390, height: 844 })
    await page.reload()
    await expect(page.getByTestId('ai-line')).toBeVisible()
    await page.screenshot({ path: `${PICS}/e2e-overview-nokey-390.png` })
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/chat')
    const box = page.getByRole('textbox').first()
    await box.fill('Hello there'); await page.keyboard.press('Enter')
    await expect(page.getByTestId('chat2-add-key')).toBeVisible()
    const tab2 = await context.newPage(); await tab2.goto('/chat')
    await expect(tab2.getByTestId('chat2-add-key')).toBeVisible()
    // the AI models window opens over the chat: never the first setup page again
    await page.getByTestId('chat2-add-key').click()
    await page.locator('[data-ai-row=anthropic]').getByRole('button', { name: 'Add key' }).click()
    await page.getByTestId('key-dialog').locator('input').fill('good-key')
    await page.getByTestId('key-dialog').getByRole('button', { name: 'Save' }).click()
    await expect(page.getByTestId('key-dialog')).toHaveCount(0)
    await page.getByTestId('models-window').getByRole('button', { name: 'Close' }).first().click()
    expect(new URL(page.url()).pathname).toBe('/chat')
    await expect.poll(async () => (await (await request.get('/__dev/calls')).json()).calls.reduce((a, b) => a + b, 0), { timeout: 30_000 }).toBe(1)
    await page.waitForTimeout(4000)
    expect((await (await request.get('/__dev/calls')).json()).calls.reduce((a, b) => a + b, 0)).toBe(1)   // sent once, not twice
    await expect(page.getByTestId('chat2-add-key')).toHaveCount(0)
    await page.screenshot({ path: `${PICS}/e2e-chat-resumed-1440.png` })
  })

  test('an own model picked in the first setup answers the first message, and one that was switched off says there is no AI', async ({ page, request }) => {
    await dev(request, { keys: [], health: {}, local: { server: 'ollama', saved: false, mode: 'none' } })
    await signUp(page, request)
    await page.locator('[data-provider=local]').click({ timeout: 40_000 })
    await page.getByRole('button', { name: 'Use qwen3.5:9b' }).click()
    await expect(page.getByRole('button', { name: 'On', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await expect(page.locator('[data-local-note]')).toBeVisible()                       // what a small model is, said once and not asked
    await page.screenshot({ path: `${PICS}/e2e-setup-own-model-1440.png` })
    await page.getByRole('button', { name: 'Open Kalmex' }).click()
    await page.waitForTimeout(1500)
    await page.goto('/chat')
    const box = page.getByRole('textbox').first()
    await box.fill('Add a task: call the plumber'); await page.keyboard.press('Enter')
    await expect(page.getByTestId('chat2-answer-text').first()).toContainText('This is the answer to: Add a task')
    await dev(request, { local: { mode: 'talk_only' } })
    await page.reload()
    await box.fill('And now?'); await page.keyboard.press('Enter')
    await expect(page.getByText('Kalmex has no AI to answer with')).toBeVisible()
    await dev(request, { local: { mode: 'full' } })                                     // on again: the waiting message goes by itself
    await page.reload()
    await expect(page.getByText('This is the answer to: And now?')).toBeVisible({ timeout: 30_000 })
  })
})
