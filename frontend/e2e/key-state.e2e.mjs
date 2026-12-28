// S10.33 point 8g: a saved key is green only when a real call worked (the stand-in answers the test call).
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


const row = (page) => page.locator('[data-ai-row=anthropic]')
async function openWindow(page, request, state) {
  await dev(request, { keys: ['ANTHROPIC_API_KEY'], health: {}, unreachable: false, local: { server: 'none', saved: false, mode: 'none' }, ...state })
  await signUp(page, request)
  await openBusinessMenu(page)
  await page.getByRole('button', { name: 'AI models', exact: true }).click()
  await page.getByTestId('models-window').waitFor()
}

for (const [w, size] of Object.entries({ 1440: [1440, 900], 390: [390, 844] })) {
  test(`a saved key is amber until tested, green only after a real call, Test again repeats it (${w})`, async ({ page, request }) => {
    await page.setViewportSize({ width: size[0], height: size[1] })
    const errors = []; page.on('pageerror', (e) => errors.push(e.message))
    await openWindow(page, request, {})
    await expect(row(page).locator('[data-fold-heading] [data-key-state]')).toHaveAttribute('data-key-state', 'untested')
    await expect(row(page)).toContainText('Untested')
    await expect(row(page)).not.toContainText('Works')
    await page.screenshot({ path: `${PICS}/e2e-keystate-untested-${w}.png` })
    await row(page).getByRole('button', { name: 'Key', exact: true }).click()
    await page.getByTestId('key-test-again').click()
    await expect(row(page).locator('[data-fold-heading] [data-key-state]')).toHaveAttribute('data-key-state', 'ok', { timeout: 10_000 })
    await expect(row(page)).toContainText('Works, checked')
    await page.screenshot({ path: `${PICS}/e2e-keystate-works-${w}.png` })
    const calls = await (await request.get('/__dev/state')).json()
    expect(calls.reduce((a, s) => a + (s.tests || 0), 0)).toBeGreaterThan(0)
    expect(errors).toEqual([])
  })

  test(`a key the provider refuses is red with its reason, one it cannot reach stays amber (${w})`, async ({ page, request }) => {
    await page.setViewportSize({ width: size[0], height: size[1] })
    await openWindow(page, request, { health: { anthropic: 'no_credit' } })
    await row(page).getByRole('button', { name: 'Key', exact: true }).click()
    await page.getByTestId('key-test-again').click()
    await expect(row(page).locator('[data-fold-heading] [data-key-state]')).toHaveAttribute('data-key-state', 'no_credit', { timeout: 10_000 })
    await expect(row(page)).toContainText('out of credit')
    await page.screenshot({ path: `${PICS}/e2e-keystate-red-${w}.png` })
  })

  test(`a provider that does not answer leaves the key amber, never green (${w})`, async ({ page, request }) => {
    await page.setViewportSize({ width: size[0], height: size[1] })
    await openWindow(page, request, { unreachable: true })
    await row(page).getByRole('button', { name: 'Key', exact: true }).click()
    await page.getByTestId('key-test-again').click()
    await expect(row(page).locator('[data-fold-heading] [data-key-state]')).toHaveAttribute('data-key-state', 'unreachable', { timeout: 10_000 })
    await expect(row(page)).toContainText('Saved, could not be tested')
  })
}
