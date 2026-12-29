import test from 'node:test'
import assert from 'node:assert/strict'
import { browserSession } from './exchangeBrowser.mjs'
import { ev, received, routing } from './eventFakes.mjs'
import { limit } from '../../testLimit.mjs'

const address = 'https://print.example.org/posters'
const hours = 'https://print.example.org/hours'
const records = [
  { query: 'same day poster printing', pages: [
    { title: 'Poster sizes and paper stock', url: 'https://paper.example.org/posters' },
    { title: 'Same day poster printing', url: address },
  ] },
  { query: 'poster printing collection times', pages: [
    { title: 'Store hours and collection', url: hours },
  ] },
  { read: address }, { read: hours },
]
const frames = rows => [
  received(1, 'q1', 'Can I print a poster and collect it today?'),
  ...rows.map((row, i) => ev(i + 2, 'lookup.done', 'q1', { op: 'read', recorded: true, figures: {},
    item: row?.read ? 'source.browse_page' : 'source.web_search', asked: row ? { evidence: [row] } : {} })),
  ev(rows.length + 2, 'request.outcome', 'q1', { outcome: 'answer', basis: 'chat', routing: routing() }),
  ev(rows.length + 3, 'answer.committed', 'q1', { kind: 'answer',
    text: `See [paper](${address}).\n\nCheck ${hours} before collection.` }),
  ev(rows.length + 4, 'request.state', 'q1', { state: 'answered' }),
]

test('chat and phone show only read sources and distinguish links to different pages of one site', { timeout: limit(180000) }, async ({ signal }) => {
  const errors = []
  for await (const { page } of browserSession({ width: 1440, height: 900 }, errors, {
    fixturePath: '/home-layout-test.html', signal, launchArgs: ['--disable-webgl'],
  })) {
    const show = (rows, phone) => page.evaluate(args => window.__show(args),
      { frames: frames(rows), chat: true, phone, setup: {} })
    const proof = page.getByTestId('search-proof')
    const toggle = proof.getByRole('button')
    const shot = async (width, state) => {
      if (!process.env.SEARCH_PROOF_SHOTS) return
      await page.evaluate(() => document.fonts.ready)
      await page.waitForTimeout(600)
      await page.screenshot({ path: `${process.env.SEARCH_PROOF_SHOTS}/${width}-${state}.png` })
    }
    await show([null], false)
    await page.getByTestId('chat2-sources').waitFor()
    assert.equal(await proof.count(), 0)
    for (const [width, height] of [[1280, 900], [390, 844]]) {
      await page.setViewportSize({ width, height })
      await page.reload()
      await page.waitForFunction(() => document.body.dataset.fixture === 'ready')
      await show(records, width < 600)
      await toggle.waitFor()
      assert.equal(await toggle.getAttribute('aria-expanded'), 'false')
      await shot(width, 'closed')
      assert.ok(await proof.evaluate(el => el.scrollWidth <= el.clientWidth + 1))
      await toggle.click()
      const links = proof.getByRole('link')
      await links.first().waitFor()
      assert.deepEqual(await links.evaluateAll(nodes => nodes.map(a => a.href)),
        [address, hours])
      const inline = page.getByTestId('chat2-answer-text').getByRole('link')
      for (const group of [inline, links]) {
        assert.equal(new Set(await group.allTextContents()).size, 2)
        assert.ok(await group.evaluateAll(nodes => nodes.every(a => a.target === '_blank' && a.relList.contains('noopener'))))
      }
      for (const row of records.slice(0, 2)) assert.ok(!(await proof.innerText()).includes(row.query))
      await shot(width, 'open')
      assert.ok(await proof.evaluate(el => el.scrollWidth <= el.clientWidth + 1))
    }
    await show([{ query: 'only hits', pages: records[0].pages }, { refused: address }], true)
    await page.getByTestId('chat2-answer-text').waitFor()
    assert.equal(await proof.count(), 0)
    await show([...records, { read: address }, { read: 'javascript:alert(1)' },
      { refused: address + 2 }, { read: hours, title: '<img>' + 'x'.repeat(300) }], true)
    await toggle.click()
    await proof.getByRole('link').first().waitFor()
    assert.equal(await proof.getByRole('link').count(), 2)
    assert.equal(await proof.locator('img').count(), 0)
    assert.ok(await proof.evaluate(el => el.scrollWidth <= el.clientWidth + 1))
  }
  assert.deepEqual(errors, [])
})
