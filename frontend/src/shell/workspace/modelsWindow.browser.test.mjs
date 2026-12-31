// The AI models window as a person sees it: on a website it offers no
// model on this computer, and it holds labels, values and buttons, no sentence that explains. Drawn in a real browser from
// the views the backend builds (test-fixtures/model-selector.test.jsx).
import assert from 'node:assert/strict'
import test from 'node:test'
import { browserSession } from '../../hud/chat2/exchangeBrowser.mjs'
import { limit } from '../../testLimit.mjs'

async function* windows(query, signal, problems) {
  for await (const { page } of browserSession({ width: 1366, height: 768 }, problems, { signal, fixturePath: `/model-selector-test.html?view=menu&${query}` })) {
    const win = page.getByTestId('models-window')
    await win.locator('[data-ai-row=anthropic] [data-model]').first().waitFor()
    const rows = () => win.locator('[data-ai-row]').evaluateAll((all) => all.map((r) => r.dataset.aiRow))
    const press = (name) => win.getByRole('button', { name, exact: true }).click()
    yield { page, win, rows, press }
  }
}

test('on a website the window has no row for a model on this computer, and no sentence that explains', { timeout: limit(180000) }, async ({ signal }) => {
  const problems = []
  for await (const { page, win, rows, press } of windows('on=website&lists=fail', signal, problems)) {
    await win.locator('[data-ai-row=kinds]').waitFor()
    assert.deepEqual(await rows(), ['anthropic', 'openai', 'google', 'kinds'])
    const said = await win.innerText()
    assert.doesNotMatch(said, /this computer|website|local model/i)
    assert.deepEqual(await win.locator('.k-hint, .k-note').allInnerTexts(), [], 'labels, values and buttons only')
    assert.doesNotMatch(said, /\w[.!?]($|\s)/m, 'no sentence')
    // what a price is stands in the head of its column
    assert.match(await win.locator('[data-model-head] > :last-child').innerText(), /^\$ in \/ out per 1M\stokens$/i)
    // the lists of models are read by themselves; a tested key reads them again
    assert.equal(await win.getByRole('button', { name: /lists/ }).count(), 0)
    const asked = () => page.evaluate(() => window.__calls.filter(([method, path]) => method === 'POST' && path.startsWith('/ai/')).map(([, path]) => path))
    assert.deepEqual(await asked(), [])
    await win.locator('[data-ai-row=anthropic]').getByRole('button', { name: 'Key', exact: true }).click()
    await press('Test again')
    await win.locator('[data-refresh-result]').waitFor()
    assert.deepEqual(await asked(), ['/ai/keys/anthropic/test', '/ai/models/refresh'])
    assert.match(await win.locator('[data-ai-row=anthropic] [data-refresh-result]').innerText(), /^Could not read the lists for Anthropic/)
    // which model does what is one more row of the list
    await press('Which model does what')
    assert.deepEqual(await win.locator('[data-ai-row][data-open=true]').evaluateAll((all) => all.map((r) => r.dataset.aiRow)), ['kinds'])
    assert.ok(await win.locator('[data-ai-row=kinds] [data-do-kind]').count() >= 2)
    await press('Change the model for Replies')
    assert.match(await win.locator('[data-kind=conversation]').innerText(), /Your default[\s\S]*Business default/)
  }
  assert.deepEqual(problems, [])
})

test("on a person's own computer the row for a local model stays, and says what it finds", { timeout: limit(180000) }, async ({ signal }) => {
  const problems = []
  for await (const { win, rows } of windows('on=computer', signal, problems)) {
    const local = win.locator('[data-ai-row=local]')
    await local.waitFor()
    assert.deepEqual(await rows(), ['anthropic', 'openai', 'google', 'local', 'kinds'])
    assert.match(await local.innerText(), /On this computer\s+Not running/)
    await local.locator('[data-fold-heading] > button').first().click()          // the row itself opens
    await local.getByRole('button', { name: 'Detect' }).waitFor()
  }
  assert.deepEqual(problems, [])
})

test('a model server that answers only with its key says so in its row and asks for it there', { timeout: limit(180000) }, async ({ signal }) => {
  const problems = []
  for await (const { page, win } of windows('on=computer&detect=key', signal, problems)) {
    const local = win.locator('[data-ai-row=local]')
    await local.getByText('Needs its key').waitFor()
    await local.locator('[data-fold-heading] > button').first().click()
    assert.match(await local.locator('[data-local-state]').innerText(), /^This server answers only with its key\./)
    const ask = local.locator('[data-local-key-ask]'), use = ask.getByRole('button', { name: 'Use this key' })
    assert.equal(await use.isDisabled(), true)
    await ask.locator('input').fill('k-1')
    assert.equal(await use.isDisabled(), false)
    await local.getByRole('button', { name: 'Detect' }).waitFor()
    if (process.env.KALMEX_KEY_SHOTS) {
      for (const [width, height] of [[1280, 800], [390, 844]]) {
        await page.setViewportSize({ width, height }); await page.waitForTimeout(500)
        await page.screenshot({ path: `${process.env.KALMEX_KEY_SHOTS}/local-key-${width}.png` })
      }
    }
  }
  assert.deepEqual(problems, [])
})

test('the window of a key: where one comes from, one main button, and a question before a key is removed', { timeout: limit(180000) }, async ({ signal }) => {
  const problems = []
  for await (const { page, win } of windows('on=website', signal, problems)) {
    await win.locator('[data-ai-row=anthropic]').getByRole('button', { name: 'Key', exact: true }).click()
    await win.locator('[data-ai-row=anthropic]').getByRole('button', { name: /^Replace/ }).click()
    const key = page.getByTestId('key-dialog')
    await key.waitFor()
    if (process.env.KALMEX_KEY_SHOTS) { await page.waitForTimeout(900); await page.screenshot({ path: process.env.KALMEX_KEY_SHOTS + '/key.png' }) }
    assert.equal(await key.getByRole('link', { name: /Get a key/ }).getAttribute('href'), 'https://console.anthropic.com')
    assert.deepEqual(await key.locator('.k-hint, .k-note').allInnerTexts(), [])
    const removed = () => page.evaluate(() => window.__calls.filter(([method]) => method === 'DELETE').length)
    await key.getByRole('button', { name: 'Remove', exact: true }).click()
    await key.getByText('Remove this key?').waitFor()
    assert.equal(await removed(), 0, 'nothing is removed before the yes')
    if (process.env.KALMEX_KEY_SHOTS) await page.screenshot({ path: process.env.KALMEX_KEY_SHOTS + '/key-ask.png' })
    await key.getByRole('button', { name: 'Keep', exact: true }).click()
    assert.equal(await key.getByText('Remove this key?').count(), 0)
  }
  assert.deepEqual(problems, [])
})
