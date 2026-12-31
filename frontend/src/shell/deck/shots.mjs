// Pictures of the command deck in every state: node src/shell/deck/shots.mjs <folder> [name ...]
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { browserSession } from '../../hud/chat2/exchangeBrowser.mjs'
import { NOW, FULL, FIRST_DAY, ZERO, READING, UNKNOWN, MAILS, HEAVY, HEAVY_MAILS } from './deckCases.mjs'

const [folder, ...only] = process.argv.slice(2)
mkdirSync(folder, { recursive: true })
const computer = [1366, 768], wide = [1920, 1080], phone = [390, 844]
const mailsOpen = page => page.locator('button[data-number="mails"]').click()
const dayOpen = page => page.locator('button[data-number="calendar"]').click()
const readingFails = async page => {
  await page.locator('[data-number]:not([aria-busy]), [data-mail]').first().waitFor()
  await page.evaluate(() => { window.answers.today = 'service_failing'; document.dispatchEvent(new Event('visibilitychange')) })
  await page.locator('[data-as-of]').waitFor()
}
const SHOTS = {
  '1-board-1366x768': [computer, { today: FULL }],
  '1-board-1920x1080': [wide, { today: FULL }],
  '1-board-1024x700': [[1024, 700], { today: FULL }],
  '1-board-768x1024': [[768, 1024], { today: FULL }],
  '2-mails-1366x768': [computer, { today: FULL, mails: MAILS }, mailsOpen],
  '2-mails-1920x1080': [wide, { today: FULL, mails: MAILS }, mailsOpen],
  '2-mails-writing-1366x768': [computer, { today: FULL, mails: MAILS }, async page => { await mailsOpen(page)
    await page.locator('[data-mail="m2"]').getByRole('button', { name: 'Draft a reply' }).click()
    await page.locator('[data-mail="m4"]').getByRole('button', { name: 'Later' }).click() }],
  '3-day-1366x768': [computer, { today: FULL }, dayOpen],
  '4-first-day-1366x768': [computer, { today: FIRST_DAY }],
  '5-zero-1366x768': [computer, { today: ZERO }],
  '5-reading-1366x768': [computer, { today: READING }],
  '5-could-not-read-1366x768': [computer, { today: UNKNOWN }],
  '5-as-of-1366x768': [computer, { today: ZERO }, readingFails],
  '5-as-of-1024x700': [[1024, 700], { today: FULL }, readingFails],
  '5-as-of-phone-390x844': [phone, { today: ZERO, phone: true, landing: true }, readingFails],
  '5-as-of-phone-360x740': [[360, 740], { today: FULL, phone: true, landing: true }, readingFails],
  '5-as-of-phone-mails-390x844': [phone, { today: FULL, mails: MAILS, phone: true, landing: true }, async page => { await mailsOpen(page); await readingFails(page) }],
  '5-nothing-read-phone-390x844': [phone, { today: 'service_failing', phone: true, landing: true }],
  '6-heavy-1366x768': [computer, { today: HEAVY }],
  '6-heavy-mails-1366x768': [computer, { today: HEAVY, mails: HEAVY_MAILS }, mailsOpen],
  '7-phone-390x844': [phone, { today: FULL, phone: true, landing: true }],
  '7-phone-whole': [phone, { today: FULL, phone: true, landing: true }, null, true],
  '7-phone-mails-390x844': [phone, { today: FULL, mails: MAILS, phone: true, landing: true }, mailsOpen],
  '7-phone-day-390x844': [phone, { today: FULL, phone: true, landing: true }, dayOpen],
  '7-phone-first-day-390x844': [phone, { today: FIRST_DAY, phone: true, landing: true, ai: { state: 'no_key', can_add_key: true } }],
  '7-phone-menu-390x844': [phone, { today: FULL, phone: true, landing: true }, page => page.getByTestId('deck-menu-btn').click()],
  '7-phone-360x740': [[360, 740], { today: HEAVY, phone: true, landing: true }],
  '7-phone-reading-390x844': [phone, { today: READING, phone: true, landing: true }],
  '7-phone-heavy-390x844': [phone, { today: HEAVY, phone: true, landing: true }],
  '8-right-to-left-1366x768': [computer, { today: FULL, language: 'he' }],
}
const problems = []
for await (const { page } of browserSession({ width: 1366, height: 768 }, problems, { fixturePath: '/deck-test.html' })) {
  await page.clock.setFixedTime(new Date(NOW))
  for (const [name, [[width, height], props, act, fullPage]] of Object.entries(SHOTS)) {
    if (only.length && !only.some(word => name.includes(word))) continue
    await page.setViewportSize({ width, height })
    await page.evaluate(props => window.__show(props), props)
    await page.getByTestId('saved-deck').waitFor()
    await page.evaluate(() => document.fonts.ready)
    if (act) await act(page)
    await page.mouse.move(0, 0)
    await page.waitForTimeout(350)
    await page.screenshot({ path: join(folder, name + '.png'), fullPage: !!fullPage, animations: 'disabled' })
  }
}
if (problems.length) { console.log(problems.join('\n')); process.exitCode = 1 }
