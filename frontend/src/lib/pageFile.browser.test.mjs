// A file of the page that is loaded later and does not come, on the built page: names with a fingerprint, style files beside them, and a
// second build put in the place of the first.
import test, { after, before } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { extname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'vite'
import { launch } from '../../../packages/kalmex-ui/test/browser/helpers.mjs'
import { limit } from '../testLimit.mjs'

const root = fileURLToPath(new URL('../../', import.meta.url))
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json' }
const folder = mkdtempSync(join(tmpdir(), 'kalmex-page-'))
let browser, server, at, now, drop, says

before(async () => {
  for (const name of ['first', 'second']) await build({ root, logLevel: 'error', envFile: false,
    build: { outDir: join(folder, name), emptyOutDir: true, rollupOptions: { input: join(root, 'page-file-test.html') } } })
  server = createServer((request, response) => {
    const path = new URL(request.url, 'http://x').pathname
    const rule = drop.find(([part, left]) => path.includes(part) && left > 0)
    if (rule) { rule[1]--; response.writeHead(503).end(); return }
    try {
      const body = readFileSync(join(folder, path === '/version.json' ? says : now, path === '/' ? 'page-file-test.html' : path))
      response.writeHead(200, { 'content-type': TYPES[extname(path)] || TYPES['.html'], 'cache-control': path.startsWith('/assets/') ? 'max-age=31536000, immutable' : 'no-cache' }).end(body)
    } catch { response.writeHead(404).end() }
  }).listen(0, '127.0.0.1')
  await new Promise(ready => server.once('listening', ready))
  at = `http://127.0.0.1:${server.address().port}/`
  browser = await launch()
})
after(async () => { await browser?.close(); server?.close(); rmSync(folder, { recursive: true, force: true }) })

/** The page of the first build with words in the chat's box, and how often it was loaded since. */
async function writing() {
  [now, says, drop] = ['first', 'first', []]
  const page = await (await browser.newContext()).newPage()
  await page.goto(at)
  await page.getByLabel('Message').fill('A half written message')
  const loads = []
  page.on('domcontentloaded', () => loads.push(page.url()))
  return { page, loads, open: () => page.getByRole('button', { name: 'Open' }).click(), message: () => page.getByLabel('Message').inputValue(),
    build: () => page.evaluate(() => document.body.dataset.build), screen: page.getByTestId('screen'),
    failed: page.getByText('Something went wrong on this screen'), newer: page.getByText('A new version of Kalmex is ready') }
}

test('a weak connection: the file is asked for again and the screen comes, with its styles', { timeout: limit(120000) }, async () => {
  for (const [part, times, how] of [['page-file-screen', 3, 'refused'], ['.css', 2, 'refused'], ['page-file-screen', 3, 'cut'], ['.css', 2, 'cut']]) {
    const { page, loads, open, screen } = await writing()
    const rule = [part, times]
    if (how === 'refused') drop = [rule]
    else await page.route(url => url.pathname.includes(part), route => rule[1]-- > 0 ? route.abort() : route.continue())
    await open()
    await screen.waitFor()
    assert.ok(rule[1] <= 0, 'it did fail before')
    assert.equal(await screen.evaluate(el => getComputedStyle(el).color), 'rgb(1, 2, 3)', part + ' ' + how)
    assert.equal(loads.length, 0, 'without loading the page anew')
    await page.context().close()
  }
})

test('a file that does not come at all: the screen with its button, and the words are there after it', { timeout: limit(60000) }, async () => {
  const { page, loads, open, screen, failed, message } = await writing()
  drop = [['page-file-screen', Infinity]]
  await open()
  await failed.waitFor()
  assert.equal(loads.length, 0)
  drop = []
  await page.getByRole('button', { name: 'Reload' }).click()
  await page.getByLabel('Message').waitFor()
  assert.equal(await message(), 'A half written message')
  await open()
  await screen.waitFor()
  await page.context().close()
})

test('a new version in place of this one: the page is loaded anew once, with the words that were written', { timeout: limit(60000) }, async () => {
  const { page, loads, open, screen, build, message } = await writing()
  const first = await build()
  now = says = 'second'
  await open()
  await page.waitForFunction(first => document.body.dataset.build && document.body.dataset.build !== first, first)
  assert.equal(await message(), 'A half written message')
  await open()
  assert.equal(await screen.innerText(), await build())
  assert.equal(loads.length, 1)
  await page.context().close()
})

test('the old page comes back although a new version is out: no circle', { timeout: limit(60000) }, async () => {
  const { page, loads, open, failed, message } = await writing()
  says = 'second'
  drop = [['page-file-screen', Infinity]]
  await open()
  for (let n = 0; n < 200 && !loads.length; n++) await page.waitForTimeout(50)
  await page.getByLabel('Message').waitFor()
  assert.equal(await message(), 'A half written message')
  await open()
  await failed.waitFor()
  await page.waitForTimeout(1500)
  assert.equal(loads.length, 1)
  await page.context().close()
})

test('what can not go along holds the page: an attached file, the words of a form, picked answers', { timeout: limit(60000) }, async () => {
  for (const [name, value] of [['pictures:c1', [{ key: 1, name: 'note.txt' }]], ['place:p1:draft', { name: 'Corner Bakery' }], ['ask:r1:given', { size: 'big' }]]) {
    const { page, loads, open, failed, newer } = await writing()
    await page.evaluate(([name, value]) => window.__keep(name, value), [name, value])
    now = says = 'second'
    await open()
    await failed.waitFor()
    await newer.waitFor()
    await page.waitForTimeout(300)
    assert.equal(loads.length, 0, name)
    await page.context().close()
  }
})
