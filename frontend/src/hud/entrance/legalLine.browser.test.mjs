// Who holds the rights stands small at the bottom of every page a person sees before signing in: whole on the screen, over
// nothing of the form and not over the language choice.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { browserSession } from '../chat2/exchangeBrowser.mjs'

const LINE = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))['auth.legal']

for (const [name, size] of [['computer', { width: 1366, height: 768 }], ['phone', { width: 375, height: 812 }]]) {
  test(`the line about the rights is whole at the bottom of the pages before signing in, on the ${name}`, async () => {
    const problems = [], found = []
    for await (const { page } of browserSession(size, problems, { fixturePath: '/entrance-test.html?clean=1' })) {
      const base = new URL(page.url()).origin
      for (const at of ['/login', '/signup', '/check-email', '/confirm', '/reset', '/reset/new']) {
        await page.goto(`${base}/entrance-test.html?clean=1&at=${at}`)
        const line = page.locator('[data-orb-legal]')
        await line.waitFor()
        await page.evaluate(() => document.fonts.ready)
        await page.waitForTimeout(300)
        if (process.env.KALMEX_SHOTS) await page.screenshot({ path: `${process.env.KALMEX_SHOTS}/legal-${name}${at.replaceAll('/', '-')}.png` })
        // the sign-up form on a phone is longer than the screen: its line is the end of the page
        const long = name === 'phone' && at === '/signup'
        if (long) {
          await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight))
          if (process.env.KALMEX_SHOTS) await page.screenshot({ path: `${process.env.KALMEX_SHOTS}/legal-phone-signup-end.png` })
        }
        found.push({ at, long, scrolls: await page.evaluate(() => document.documentElement.scrollHeight > window.innerHeight), ...await page.evaluate(() => {
          const box = (el) => el?.getBoundingClientRect()
          const line = box(document.querySelector('[data-orb-legal]'))
          const over = [...document.querySelectorAll('[data-orb-content], [data-orb-language]')].filter((el) => {
            const b = box(el)
            return b.width && b.bottom > line.top && b.top < line.bottom && b.right > line.left && b.left < line.right
          }).map((el) => Object.keys(el.dataset)[0])
          return { text: document.querySelector('[data-orb-legal]').innerText, top: Math.round(line.top), bottom: Math.round(line.bottom),
            left: Math.round(line.left), right: Math.round(line.right), over, wide: document.documentElement.scrollWidth }
        }) })
      }
    }
    for (const it of found) {
      const said = JSON.stringify(it)
      assert.equal(it.text, LINE)
      assert.deepEqual(it.over, [], said)
      assert.ok(it.left >= 0 && it.right <= size.width && it.wide <= size.width, said)
      assert.ok(it.bottom <= size.height, said)
      assert.equal(it.scrolls, it.long, said)
      assert.ok(size.height - it.bottom <= 24, `at the bottom edge: ${said}`)
    }
    assert.deepEqual(problems, [])
  })
}
