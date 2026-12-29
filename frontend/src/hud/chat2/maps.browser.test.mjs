import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { browserSession } from './exchangeBrowser.mjs'
import { ev, received, routing } from './eventFakes.mjs'
import { limit } from '../../testLimit.mjs'

const sample = { question: 'Where can I buy glue in Ulm?', text: 'Store\nAddress: Main Street, Ulm\nClosed',
  links: [{ name: 'Store', url: 'https://maps.google.com/maps?cid=42' }], seconds: 300 }
const frames = question => [
  received(1, 'q1', question),
  ev(2, 'lookup.done', 'q1', { op: 'read', recorded: true, figures: {},
    item: 'source.maps_lookup', asked: { evidence: [{ maps: true }] } }),
  ev(3, 'request.outcome', 'q1', { outcome: 'answer', basis: 'chat', routing: routing() }),
  ev(4, 'answer.committed', 'q1', { kind: 'answer', text: 'Here are the Google Maps results.' }),
  ev(5, 'request.state', 'q1', { state: 'answered' }),
]

test('private Maps cards keep every place and direct citation at both sizes', { timeout: limit(180000) }, async ({ signal }) => {
  const errors = []
  const cards = process.env.MAPS_REPLAY ? JSON.parse(readFileSync(process.env.MAPS_REPLAY, 'utf8')) : [sample]
  for await (const { page } of browserSession({ width: 1440, height: 900 }, errors, {
    fixturePath: '/home-layout-test.html', signal, launchArgs: ['--disable-webgl'],
  })) {
    const show = (card, phone) => page.evaluate(args => window.__show(args),
      { frames: frames(card?.question || sample.question), chat: true, phone, setup: { sources: card ? [{ maps: card }] : [] } })
    const section = page.getByTestId('maps-card')
    for (const [width, height] of [[1440, 900], [390, 844]]) {
      await page.setViewportSize({ width, height })
      for (const [index, card] of cards.entries()) {
        await page.reload()
        await page.waitForFunction(() => document.body.dataset.fixture === 'ready')
        await show(card, width < 600)
        await section.waitFor({ timeout: 8000 })
        await page.evaluate(() => document.fonts.ready)
        await section.getByRole('link').first().waitFor({ timeout: 8000 })
        assert.deepEqual(await section.getByRole('link').evaluateAll(nodes => nodes.map(a => a.getAttribute('href'))),
          card.links.map(link => link.url))
        assert.ok(await section.evaluate(el => el.scrollWidth <= el.clientWidth + 1))
        assert.ok(!(await section.innerText()).includes('Call first'))
        if (card.outside) await page.getByText('Some of these are outside ' + card.outside + '.').waitFor()
        if (process.env.MAPS_SHOTS && (index === 0 || card.outside === 'Ulm')) {
          await page.waitForTimeout(500)
          await page.getByTestId('chat2-answer-text').first().evaluate(el => el.scrollIntoView({ block: 'start' }))
          await page.waitForTimeout(350)
          const file = process.env.MAPS_SHOTS + '/' + width + '-' + index
          await page.screenshot({ path: file + '.png' })
          await section.getByRole('link').last().evaluate(el => el.scrollIntoView({ block: 'center' }))
          await page.waitForTimeout(350)
          await page.screenshot({ path: file + '-links.png' })
        }
      }
    }
    await page.reload()
    await page.waitForFunction(() => document.body.dataset.fixture === 'ready')
    await show({ expired: true }, true)
    await page.getByText('These results have expired. Search again.').waitFor()
    assert.equal(await section.count(), 0)
    assert.deepEqual(errors, [])
  }
})
