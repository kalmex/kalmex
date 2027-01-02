import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'
import { chromium } from '@playwright/test'
import { existsSync, realpathSync } from 'node:fs'
import { resolve } from 'node:path'
import { limit } from '../../testLimit.mjs'

test('system check browser: stays open on green and opens repair destinations', { timeout: limit(180000) }, async () => {
  // Mutation copies share installed packages, never Vite's compiled React modules.
  const server = await createServer({ cacheDir: resolve('.cache', `system-check-${process.pid}`),
    server: { host: '127.0.0.1', port: Number(process.env.KALMEX_TEST_PORT || 0), fs: { allow: [resolve('..'), realpathSync('node_modules')] } } })
  let browser
  try {
    await server.listen()
    const base = `http://127.0.0.1:${server.httpServer.address().port}`
    const executablePath = [process.env.KALMEX_BROWSER, '/usr/bin/google-chrome', '/usr/bin/chromium',
      'C:/Program Files/Google/Chrome/Application/chrome.exe',
      'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].filter(Boolean).find(existsSync)
    browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) })
    const page = await browser.newPage({ reducedMotion: 'reduce' })
    page.setDefaultNavigationTimeout(90000)
    page.setDefaultTimeout(30000)
    await page.route('**/*', route => new URL(route.request().url()).hostname === '127.0.0.1' ? route.continue() : route.abort())
    const open = path => page.goto(`${base}/${path}`, { waitUntil: 'domcontentloaded' })
    await open('system-check-preview.html?state=pass')
    await page.locator('[data-testid="system-check"]').waitFor()
    await page.getByText('Everything works', { exact: true }).waitFor()
    await page.waitForTimeout(1600)
    assert.equal(await page.getByTestId('system-check').isVisible(), true)
    await open('system-check-preview.html?state=timeout')
    await page.getByTestId('system-check').waitFor()
    await page.getByTestId('system-check').locator('button').last().click()
    await page.getByTestId('system-check').waitFor({ state: 'hidden' })
    for (const state of ['fail', 'unknown', 'timeout']) {
      await open(`system-check-preview.html?state=${state}`)
      await page.getByRole('button', { name: 'Check again', exact: true }).waitFor()
      await page.waitForTimeout(1500)
      assert.equal(await page.locator('[data-testid="system-check"]').isVisible(), true, `${state} must stay open`)
      const said = await page.locator('[data-testid="system-check"]').innerText()
      assert.doesNotMatch(said, /\b[a-z]+\.[a-z]+\.[a-z]+\b/, 'a key stands in the place of its words')
      // an account that lost its access, and a last backup that is not valid
      if (state === 'fail') assert.equal(await page.locator('[data-testid="system-check"]').getByText('Failed', { exact: true }).count(), 2)
    }
    await open('entrance-test.html?view=main&failed=spending')
    await page.getByTestId('system-check').getByText('Cap reached', { exact: true }).waitFor()
    for (const [key, label, destination] of [['ai_keys', 'AI keys', '[data-testid="ai-keys"]'],
      ['database', 'Database', '#system-service'], ['update', 'Updates', '#system-update']]) {
      await open(`entrance-test.html?view=main&failed=${key}`)
      await page.getByRole('button', { name: `Fix: ${label}`, exact: true }).click()
      if (key === 'ai_keys') await page.locator(destination).waitFor()
      else await page.getByText(key === 'database' ? 'Service connection' : 'Server update', { exact: true }).waitFor()
    }
  } finally {
    await browser?.close()
    await server.close()
  }
})
