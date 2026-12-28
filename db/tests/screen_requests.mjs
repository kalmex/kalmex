// The browser of test_screen_requests_db.py: opens the built web app as a signed-in person, does the steps it is given and
// counts what each window asks the server in each of them, by address. Prints one JSON line:
//   { steps: { name: [{ all, by: { address: n }, twice: [address asked while the same one was out] }] }, problems }
import { createRequire } from 'node:module'
import { existsSync, readFileSync } from 'node:fs'
import { serveDist } from '../../frontend/scripts/serve-dist.mjs'

const require = createRequire(new URL('../../frontend/package.json', import.meta.url))
const { chromium } = require('@playwright/test')
const input = JSON.parse(readFileSync(0, 'utf8'))
const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi
const LINES = /\/(stream|live)$/                       // open for minutes: not a read of a list
const pause = ms => new Promise(done => setTimeout(done, ms))

function addressOf(request) {
  const url = new URL(request.url())
  return `${request.method()} ${url.pathname.replace(UUID, '{id}')}${url.searchParams.has('chat') ? '?chat' : ''}`
}

const site = await serveDist({ root: input.dist })
const executablePath = [process.env.KALMEX_BROWSER, '/usr/bin/google-chrome', '/usr/bin/chromium',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].filter(Boolean).find(existsSync)
const browser = await chromium.launch({ executablePath, args: ['--disable-web-security', '--disable-gpu'] })
const problems = []

async function openWindow(context) {
  const page = await context.newPage()
  let asked = [], twice = []
  const out = new Map()                                 // the reads that are under way
  page.on('pageerror', error => problems.push(error.message))
  page.on('request', request => {
    if (!request.url().startsWith(input.backend) || request.method() === 'OPTIONS') return
    const address = addressOf(request)
    asked.push(address)
    if (request.method() !== 'GET' || LINES.test(address)) return
    if ([...out.values()].includes(request.url())) twice.push(address)
    out.set(request, request.url())
  })
  page.on('requestfinished', request => out.delete(request))
  page.on('requestfailed', request => out.delete(request))
  await page.goto(`http://127.0.0.1:${site.port}/chat`)
  await page.getByTestId('chat2-input').waitFor({ timeout: 60000 })
  return { page, clear() { asked = []; twice = [] }, count() {
    const by = {}
    for (const address of asked) by[address] = (by[address] || 0) + 1
    return { all: asked.length, by: Object.fromEntries(Object.entries(by).sort((a, b) => b[1] - a[1])), twice }
  } }
}

const seen = (page, words) => page.getByText(words, { exact: false }).last().waitFor({ timeout: 90000 })

/** The tab goes to the back or comes to the front, as the browser says it to the page. */
const show = (page, visible) => page.evaluate(on => {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (on ? 'visible' : 'hidden') })
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => !on })
  document.dispatchEvent(new Event('visibilitychange'))
  if (on) window.dispatchEvent(new Event('focus'))
}, visible)

const steps = {}
try {
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 }, reducedMotion: 'reduce' })
  await context.addInitScript(([session, person]) => {
    localStorage.setItem('kalmex-auth', session)
    localStorage.setItem(`kalmex.hud.flow.${person}`, '1')          // the steps of an answer stand beside the chat
  }, [JSON.stringify(input.session), input.session.user.id])
  if (input.clock) await context.clock.install()
  const windows = []
  for (const step of input.steps) {
    for (const window of windows) window.clear()
    if (step.open) windows.push(await openWindow(context))
    const [{ page }] = windows
    if (step.say) {
      const box = page.getByTestId('chat2-input')
      await box.click()
      await box.pressSequentially(step.say, { delay: 10 })
      await box.press('Enter')
    }
    if (step.press) await page.getByRole('button', { name: step.press, exact: true }).first().click()
    if (step.away) {
      await show(page, false)
      if (input.clock) await page.clock.fastForward(step.away)
      await pause(500)
      await show(page, true)
    }
    if (step.sees) await seen(page, step.sees)
    await pause(step.rest ?? 5000)                      // what follows an answer: its cost, the lists it changed
    if (process.env.KALMEX_SCREEN_SHOTS) await page.screenshot({ path: `${process.env.KALMEX_SCREEN_SHOTS}/${step.name}.png` })
    steps[step.name] = windows.map(window => window.count())
  }
} catch (error) {
  problems.push(String(error?.message || error))
} finally {
  await browser.close()
  await site.close()
}
console.log(JSON.stringify({ steps, problems }))
