// S10.33 E7 and E8: the AI models window says one thing at a time. Against scripts/selfhost-standin.mjs,
// never a real AI. Run: npx playwright test -c playwright.selfhost.config.mjs
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'

const PICS = process.env.SH_PICS || '../../../checks/any-provider/pics'
mkdirSync(PICS, { recursive: true })
let n = 0
const dev = (request, body) => request.post('/__dev/set', { data: body })

async function signUp(page, request) {
  const email = `win.${Date.now()}.${n++}@example.com`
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
async function openWindow(page) {
  await page.getByRole('button', { name: 'Got it' }).click({ timeout: 3000 }).catch(() => {})
  // a press during the opening only skips it: wait until the screen stands
  await page.waitForFunction(() => !document.querySelector('.hud-windows')?.dataset.entrance)
  if (page.viewportSize().width < 720) {
    await page.waitForTimeout(6000)
    await page.getByRole('button', { name: 'Menu', exact: true }).first().click()
    await page.locator('button:has-text("Test Studio")').first().click({ force: true })
  } else await page.getByTestId('business-switcher').click()
  // the places stand in categories that open in the same window
  for (const id of ['settings']) if (await page.locator(`[data-places=${id}]`).getAttribute('data-open') === 'false') await page.locator(`[data-places=${id}] > button`).click()
  await page.getByRole('button', { name: 'AI models', exact: true }).click()
  await page.getByTestId('models-window').waitFor()
}

for (const [w, size] of Object.entries({ 1440: [1440, 900], 390: [390, 844] })) {
  test(`the AI models window at ${w}: first provider open, the local model found by itself, Use, On and Off with one warning`, async ({ page, request }) => {
    await page.setViewportSize({ width: size[0], height: size[1] })
    const errors = []; page.on('pageerror', (e) => errors.push(e.message))
    await dev(request, { keys: [], health: {}, local: { server: 'none', saved: false, mode: 'none' } })
    await signUp(page, request)
    await page.getByRole('button', { name: 'Set up later' }).click({ timeout: 40_000 })
    await openWindow(page)
    await expect(page.locator('[data-ai-row]')).toHaveCount(5)
    expect(await page.locator('[data-ai-row][data-state]').evaluateAll((e) => e.map((x) => `${x.dataset.aiRow}:${x.dataset.state}`)))
      .toEqual(['anthropic:noKey', 'openai:noKey', 'google:noKey', 'local:notRunning'])
    // with the first provider open the window needs no scrolling at the computer size
    if (w === '1440') {
      const [scroll, client] = await page.locator('.k-win').first().evaluate((el) => [el.scrollHeight, el.clientHeight])
      expect(scroll).toBeLessThanOrEqual(client)
    }
    await page.screenshot({ path: `${PICS}/e2e-window-closed-${w}.png` })
    await dev(request, { local: { server: 'ollama' } })                     // the row looks again by itself
    await expect(page.locator('[data-ai-row=local][data-state=ready]')).toBeVisible({ timeout: 20_000 })
    await page.locator('[data-ai-row=local] [data-fold-heading] > button').first().click()
    await page.getByRole('button', { name: 'Use qwen3:8b' }).click()          // press 2: a model on this computer is in use
    await expect(page.locator('[data-local-in-use]')).toBeVisible()
    await page.screenshot({ path: `${PICS}/e2e-window-local-open-${w}.png` })
    // without any key it answers at once, and the window says what a small model is; switched off and on again it asks once
    await expect(page.getByRole('button', { name: 'On', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await expect(page.locator('[data-local-note]')).toHaveCount(1)
    await page.getByRole('button', { name: 'Off', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Off', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await page.getByRole('button', { name: 'On', exact: true }).click()
    await expect(page.locator('[data-local-warning]')).toHaveCount(1)       // below the measured minimum: one warning
    await page.getByRole('button', { name: 'Use it', exact: true }).click()
    await expect(page.getByRole('button', { name: 'On', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await expect(page.locator('[data-ai-row=local] [data-fold-heading]')).toContainText('In use')
    await expect(page.locator('[data-ai-list] [data-using]')).toHaveCount(0)
    await expect(page.locator('[data-local-warning]')).toHaveCount(0)
    await page.screenshot({ path: `${PICS}/e2e-window-everything-${w}.png` })
    // taking the model away stands under it, asks once, and leaves the window as it was
    await page.getByRole('button', { name: 'Remove my local model' }).click()
    await expect(page.getByText('Stop using it? It stays on your computer.')).toBeVisible()
    await page.locator('[data-ai-row=local]').getByRole('button', { name: 'Remove', exact: true }).click()
    await expect(page.locator('[data-local-in-use]')).toHaveCount(0)
    await expect(page.getByTestId('models-window')).toBeVisible()
    expect(errors).toEqual([])
  })
}

// E8: the check runs in the background, visibly: bar, count and time left, "You can close this window", a row in the Work
// window, a notice with the result that opens it, a stuck server named, an interrupted run with "Check again".
test('the model check in the background: progress, the Work row, the notice, a stuck server, an interrupted run', async ({ page, request }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const errors = []; page.on('pageerror', (e) => errors.push(e.message))
  await dev(request, { keys: [], health: {}, local: { server: 'ollama', saved: true, mode: 'talk_only', check: 'none', checkMs: 500 } })
  await signUp(page, request)
  await page.waitForFunction(() => Object.keys(localStorage).some((k) => /auth|supabase|sb-/i.test(k)), null, { timeout: 40_000 })
  await page.getByRole('button', { name: 'Set up later' }).click({ timeout: 6000 }).catch(() => {})
  await openWindow(page)
  await page.locator('[data-ai-row=local] [data-fold-heading] > button').first().click()
  await page.locator('[data-local-more]').click()
  await page.getByRole('button', { name: 'Check this model' }).click()
  const bar = page.locator('[data-local-check-progress] progress')
  await expect(bar).toBeVisible()
  await expect(page.locator('[data-check-progress]')).toContainText(/of 30 cases/)
  await expect(page.locator('[data-local-check-close]')).toHaveText('You can close this window. Kalmex tells you when it is done.')
  await page.locator('[data-local-check-close]').scrollIntoViewIfNeeded()
  await page.screenshot({ path: `${PICS}/e2e-check-running-window-1440.png` })
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('models-window')).toHaveCount(0)
  await page.getByRole('button', { name: /Open work/ }).click()
  await page.getByRole('button', { name: 'Work and reports' }).click()      // what waits for the person stands first
  await expect(page.locator('[data-check-row=running]')).toBeVisible({ timeout: 10_000 })
  await expect(page.locator('[data-check-row] progress')).toBeVisible()
  await page.screenshot({ path: `${PICS}/e2e-check-running-work-1440.png` })
  await page.keyboard.press('Escape')
  // it ends by itself: the notice says so with the button that opens the result
  await expect(page.locator('[data-testid=ai-line][data-ai-state=check]')).toContainText('The check of your model is finished', { timeout: 45_000 })
  await page.screenshot({ path: `${PICS}/e2e-check-notice-1440.png` })
  await page.getByTestId('ai-line-button').click()
  await expect(page.getByTestId('models-window')).toBeVisible()
  await expect(page.locator('[data-local-check-result]')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.locator('[data-testid=ai-line][data-ai-state=check]')).toHaveCount(0)      // opened once: not news again
  // a stuck server: no score, the plain line, Check again
  await dev(request, { local: { check: 'failed', reason: 'stuck' } })
  await page.reload()
  await openWindow(page)
  await page.locator('[data-ai-row=local] [data-fold-heading] > button').first().click()
  await page.locator('[data-local-more]').click()
  await expect(page.locator('[data-local-check-failed]')).toContainText('The model server is stuck. Restart Ollama, then check again.')
  await expect(page.locator('[data-local-check-result]')).toHaveCount(0)
  await page.locator('[data-local-check-failed]').scrollIntoViewIfNeeded()
  await page.screenshot({ path: `${PICS}/e2e-check-stuck-1440.png` })
  // Kalmex was restarted during the check: interrupted, with Check again
  await dev(request, { local: { check: 'interrupted', checkAt: Date.now() } })
  await page.reload()
  await openWindow(page)
  await page.locator('[data-ai-row=local] [data-fold-heading] > button').first().click()
  await page.locator('[data-local-more]').click()
  await expect(page.locator('[data-local-check-interrupted]')).toContainText('interrupted')
  await page.locator('[data-local-check-interrupted]').scrollIntoViewIfNeeded()
  await page.screenshot({ path: `${PICS}/e2e-check-interrupted-1440.png` })
  await page.getByRole('button', { name: 'Check again' }).click()
  await expect(page.locator('[data-local-check-progress]')).toBeVisible()
  expect(errors).toEqual([])
})

test('the model check at 390: bar, count, time left and the close line fit the phone', async ({ page, request }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const errors = []; page.on('pageerror', (e) => errors.push(e.message))
  await dev(request, { keys: [], health: {}, local: { server: 'ollama', saved: true, mode: 'talk_only', check: 'none', checkMs: 4000 } })
  await signUp(page, request)
  await page.waitForFunction(() => Object.keys(localStorage).some((k) => /auth|supabase|sb-/i.test(k)), null, { timeout: 40_000 })
  await page.getByRole('button', { name: 'Set up later' }).click({ timeout: 6000 }).catch(() => {})
  await openWindow(page)
  await page.locator('[data-ai-row=local] [data-fold-heading] > button').first().click()
  await page.locator('[data-local-more]').click()
  await page.getByRole('button', { name: 'Check this model' }).click()
  await expect(page.locator('[data-check-progress]')).toContainText(/of 30 cases/)
  await page.locator('[data-local-check-close]').scrollIntoViewIfNeeded()
  await page.screenshot({ path: `${PICS}/e2e-check-running-window-390.png` })
  expect(errors).toEqual([])
})

// S18.383. The actual app, the existing local stand-in and the generated GET /models views.
async function catalogueChat(page, request, count) {
  const keys = ['ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GOOGLE_API_KEY'].slice(0, count)
  await dev(request, { keys, health: {}, unreachable: false, local: { server: 'none', saved: false, mode: 'none' } })
  await page.route('**/api/ai/local', route => route.fulfill({ json: { self_hosted: false } }))
  await page.route('**/api/ai/state', async route => {
    const response = await route.fetch()
    const state = await response.json()
    for (const key of Object.values(state.keys)) key.state = 'ok'
    await route.fulfill({ json: state })
  })
  await signUp(page, request)
  await page.waitForFunction(() => Object.keys(localStorage).some(k => /auth|supabase|sb-/i.test(k)))
  await page.waitForFunction(() => !location.hash.includes('access_token'))
  if (!count) {
    const later = page.getByRole('button', { name: 'Set up later' })
    await later.click()
    await expect(later).toBeHidden()
  }
  await page.goto('/chat')
  await page.getByTestId(count ? 'chat-model' : 'chat-add-key-button').waitFor()
}

async function openFromChat(page) {
  await page.getByTestId('chat-model').click()
  await page.getByTestId('chat-model-all').click()
  await page.getByTestId('models-window').waitFor()
}

const fold = (page, id) => page.locator(`[data-ai-row="${id}"]`)
const named = (parent, name) => parent.getByRole('button', { name, exact: true })
const closeModels = async page => {
  await named(page.getByTestId('models-window'), 'Close').first().click()
  await expect(page.getByTestId('models-window')).toHaveCount(0)
}

for (const [width, height] of [[1440, 900], [390, 844]]) {
  for (const count of [0, 1, 3]) test(`catalogue ${width} with ${count} keys`, async ({ page, request }) => {
    await page.setViewportSize({ width, height })
    await catalogueChat(page, request, count)
    const win = page.getByTestId('models-window')
    const first = fold(page, 'anthropic')
    const capture = async (suffix = '') => {
      expect(await win.locator('[data-ai-row]').evaluateAll(rows => rows.map(r => r.dataset.aiRow))).toEqual(['anthropic', 'openai', 'google', 'kinds'])
      await expect(first.locator('[data-model]')).toHaveCount(6)
      await page.evaluate(() => document.fonts.ready)
      await page.mouse.move(1, 1)
      await page.waitForTimeout(400)
      await page.screenshot({ path: `${PICS}/models-${width}-${count}${suffix}.png` })
      await expect(win.locator('[data-model-head]')).toContainText('$ in / out per 1M tokens')
      expect(await win.locator('[data-ai-row], [data-model], [data-rate], [data-fold-heading]').evaluateAll(
        nodes => nodes.filter(n => n.scrollWidth > n.clientWidth + 1).map(n => n.tagName))).toEqual([])
    }
    if (!count) {
      for (const id of ['anthropic', 'openai', 'google']) {
        let presses = 0
        const press = async target => { await target.click(); presses++ }
        await press(page.getByTestId('chat-add-key-button'))
        const row = fold(page, id)
        await expect(first).toHaveAttribute('data-open', 'true')
        if (id !== 'anthropic') await press(row.locator('[data-fold-heading] button').first())
        await expect(row.locator('[data-model]').first()).toBeVisible()
        await expect(row.getByRole('button', { name: /^Use / })).toHaveCount(0)
        expect(presses).toBeLessThanOrEqual(2)
        if (id === 'anthropic') {
          await capture()
          await named(first, 'Add key').click()
          await expect(page.getByTestId('key-dialog')).toBeVisible()
          await named(page.getByTestId('key-dialog'), 'Close').first().click()
        }
        await closeModels(page)
      }
      return
    }
    await openFromChat(page)
    await expect(win.locator('[data-key-state=ok]')).toHaveCount(count)
    await expect(first.locator('[data-using]')).toContainText('Sonnet')
    if (width === 390) await capture()
    await named(first, 'Claude Sonnet 5.5').click()
    await expect(first.locator('[data-model-detail]')).toContainText('Reads at once')
    await capture(width === 390 ? '-detail' : '')
    await named(first, 'Use Claude Haiku 5.5').click()
    await expect(first.locator('[data-using]')).toContainText('Haiku')
    if (width >= 720) await expect(page.getByTestId('chat-model')).toContainText('Claude Haiku 5.5')
    await named(first, 'Key').click()
    const lists = page.waitForResponse(r => r.url().endsWith('/ai/models/refresh') && r.ok())
    await named(first, 'Test again').click()
    await lists
    await expect(win.locator('[data-refresh-result]')).toHaveCount(0)
    await named(win, 'Which model does what').click()
    await expect(win.locator('[data-do-kind]')).toHaveCount(3)
    await named(win, 'Change the model for Replies').click()
    await expect(win.locator('[data-kind=conversation]')).toContainText('Business default')
    await closeModels(page)
    await expect(page.getByTestId('chat-model')).toContainText('Claude Haiku 5.5')
  })
}

test('catalogue member, retired choice, new id and forty older models', async ({ page, request }) => {
  await catalogueChat(page, request, 1)
  await page.route('**/api/models', async route => {
    const json = await (await route.fetch()).json()
    json.manages = false
    json.models = json.models.filter(m => m.status === 'current')
    for (let i = 1; i <= 39; ++i) json.models.push({ id: 'old-' + i, provider: 'anthropic', status: 'legacy' })
    await route.fulfill({ json })
  })
  await page.route('**/api/ai/models', route => route.fulfill({ json: { can_change: false, models: [
    { id: 'claude-sonnet-5-5', provider: 'anthropic', state: 'retired' },
    { id: 'future-9', provider: 'anthropic', state: 'new' },
  ] } }))
  await openFromChat(page)
  const win = page.getByTestId('models-window')
  const first = fold(page, 'anthropic')
  await expect(first.locator('[data-model=future-9]')).toContainText('New')
  await expect(win.getByRole('button', { name: /^(Key|Add key)$/ })).toHaveCount(0)
  await named(first, 'future-9').click()
  await expect(first.locator('[data-model-detail]')).toContainText('price not checked')
  await named(first, 'Show 40 older models').click()
  await expect(first.locator('[data-model^=old-]').first()).toHaveAttribute('data-model', 'old-39')
  await expect(first.locator('[data-model^=old-]').last()).toHaveAttribute('data-model', 'old-1')
  const retired = first.locator('[data-model=claude-sonnet-5-5]')
  await expect(retired).toContainText('Retired')
  await expect(retired.locator('[data-rate]')).toHaveText('2 / 10')
  await expect(retired).not.toHaveAttribute('data-using', 'true')
  await expect(retired.locator('button + button')).toHaveCount(0)
  await named(retired, 'Claude Sonnet 5.5').click()
  await expect(first.locator('[data-model-detail]')).toContainText('Retired')
  await named(win, 'Which model does what').click()
  await named(win, 'Change the model for Replies').click()
  await expect(win.locator('[data-kind=conversation]')).toContainText('Business default')
  await expect(win.getByRole('button', { name: /^Business default/ })).toHaveCount(0)
})


for (const reason of ['rejected', 'no_credit']) test(`catalogue blocks Use for ${reason}, and a test that fails asks for no lists`, async ({ page, request }) => {
  await catalogueChat(page, request, 1)
  await page.unroute('**/api/ai/state')
  await dev(request, { health: { anthropic: reason } })
  await page.reload()
  await openFromChat(page)
  const row = fold(page, 'anthropic')
  await expect(row).toHaveAttribute('data-state', reason)
  await expect(row.getByRole('button', { name: /^Use / })).toHaveCount(0)
  await named(row, 'Claude Sonnet 5.5').click()
  await expect(row.locator('[data-model-detail]')).toContainText(reason === 'rejected' ? 'did not accept' : 'out of credit')
  let lists = 0
  page.on('request', r => { if (r.url().endsWith('/ai/models/refresh')) lists++ })
  await named(row, 'Key').click()
  await named(row, 'Test again').click()
  await expect(row.locator(`[data-fold-body] [data-key-state=${reason}]`)).toBeVisible()
  expect(lists).toBe(0)
})
