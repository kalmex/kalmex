// The account's token, business selection and sign-out against the local stand-in.
import { test, expect } from '@playwright/test'
import { newPerson, inside, businesses, shot, AUTH } from './helpers.mjs'

const requests = async () => (await fetch(`${AUTH}/__dev/requests`)).json()
const tokenIn = (page) => page.evaluate(() => { try { return JSON.parse(localStorage.getItem('kalmex-auth')).access_token } catch { return null } })

test('every backend request carries the token, and every business request names the open business', async ({ page, isMobile }) => {
  test.skip(isMobile, 'the phone page asks only for the account; the HUD asks the business too')
  const since = Date.now()
  await newPerson(page)
  await page.waitForTimeout(800)
  const mine = (await requests()).filter((r) => r.at >= since)
  expect(mine.length).toBeGreaterThan(2)
  for (const r of mine) expect(r.token, `${r.method} ${r.path}`).toBe(true)
  const business = mine.filter((r) => r.path.startsWith('/brain/') || /^\/workspaces\/[0-9a-f-]{36}/.test(r.path))
  expect(business.length, 'the HUD asked the business for something').toBeGreaterThan(0)
  const ids = new Set(business.map((r) => r.workspace))
  expect(ids.size, 'one business named').toBe(1)
  expect([...ids][0]).toMatch(/^[0-9a-f-]{36}$/)
  // the account itself is asked without a business (it must work even when the remembered one is gone)
  expect(mine.find((r) => r.path === '/account/me').workspace).toBeNull()
})

test('the switcher: the business named at sign-up, a second one made and opened, and back again', async ({ page }, info) => {
  await newPerson(page, { business: 'Test Studio' })
  const list = await businesses(page, 'Test Studio')
  await expect(list.getByText('Owner')).toBeVisible()
  await list.getByTestId('new-business').click()
  const dialog = page.getByTestId('new-business-dialog')
  await dialog.getByLabel('Name of a new business').fill('Second Shop')
  await dialog.getByRole('button', { name: 'Create', exact: true }).click()
  // the page reloads into the new business, which has no AI key either: nothing of the first one stays on screen
  await inside(page)
  await businesses(page, 'Second Shop')
  await shot(page, `${info.project.name}-8-businesses`)
  const current = page.getByTestId('business-current')
  await expect(current).toContainText('Second Shop')
  await expect(current).not.toContainText('Test Studio')
  await page.getByTestId('business-choice').locator('button').first().click()
  await page.locator('[data-row]').filter({ hasText: 'Test Studio' }).click()
  await inside(page)
  // remembered on this browser: a reload stays in it
  await page.reload()
  await businesses(page, 'Test Studio')
  await expect(current.getByRole('heading')).toHaveText('Test Studio')
})

test('signing out ends the session on the server: its token is refused from then on', async ({ page }) => {
  await newPerson(page)
  const token = await tokenIn(page)
  expect(token).toBeTruthy()
  expect((await fetch(`${AUTH}/account/me`, { headers: { Authorization: `Bearer ${token}` } })).status).toBe(200)
  await (await businesses(page)).getByRole('button', { name: 'Log out' }).click()
  await expect(page).toHaveURL(/\/login(\?.*)?$/)
  expect((await fetch(`${AUTH}/account/me`, { headers: { Authorization: `Bearer ${token}` } })).status).toBe(401)
})
