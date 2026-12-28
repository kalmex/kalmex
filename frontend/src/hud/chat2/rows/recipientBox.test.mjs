// S18 - B6-P2-REDESIGN, acceptance line 2: the approval card draws every recipient in an isolated left-to-right box,
// and the address or number sent is byte for byte the one drawn. The values include the independent check's M1 probe
// strings (checks/check-b6-p0-p2: bidi paragraph separators U+001C to U+001E, U+0085, U+2029, Arabic and Hebrew
// context). Three layers: the units (node), the real box rendered to markup (react-dom/server over the real kit parts),
// and the drawn order measured in a real browser (local Chrome or Edge, no network) with right-to-left text, Arabic
// words and paragraph separators around the card. The browser part runs wherever a browser is installed (CI runners
// have one); with none it fails when KALMEX_BROWSER_REQUIRED=1 and is reported as not run otherwise.
import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { recipientUnits, valueOfUnits } from './recipientUnits.js'

const HE = '\u05e9\u05dc\u05d5\u05dd'          // a Hebrew word
const AR = '\u0627\u062a\u0635\u0644'          // an Arabic word
// recipient values as the action holds them: plain ones, the M1 probe strings themselves, and every hidden kind
export const VALUES = [
  'ruth@example.com', '0501234567', '050-123-4567', '0501 234 567', '+972-50-123-4567', '12@34.example', 'ru%th@example.com',
  '1234567',
  HE + '\nabc \x1c 12@34.example', HE + '\nabc \x85 12@34.example', HE + '\nabc \u2029 12@34.example', HE + '\nabc \x1c 0501 234 567',
  HE + '\nabc \u2029 0501 234 567', HE + '\nabc \x1d 0501 234 567', 'abc \x1e 0501 234 567',
  'call ' + AR + ' 050-123-4567 now', AR + ' +972-50-123-4567', '\u0661\u0662 12@34.example', 'send to \u05e9\u05e8\u05d4 12@34.example',
  '0501\u200f234 567', 'ruth\u202e@example.com\u202c', 'ru\u00adth@example.com', 'x\u200bruth@example.com', 'ru\u034fth@example.com',
  '050\u2028123', '\u0627\u0644' + '0501234567', HE + ' ' + AR + ' 12@34.example',
]
const HIDDEN = /[\p{C}\p{Z}\p{M}]/u

test('2: the units hold every code point of the value, in order, and draw every hidden one as its code', () => {
  for (const v of VALUES) {
    const units = recipientUnits(v)
    assert.equal(valueOfUnits(units), v, JSON.stringify(v))
    assert.deepEqual(units.map(u => u.cp), Array.from(v).map(c => c.codePointAt(0)))
    for (const u of units) {
      const ch = String.fromCodePoint(u.cp)
      if (ch !== ' ' && HIDDEN.test(ch)) assert.equal(u.text, 'U+' + u.cp.toString(16).toUpperCase().padStart(4, '0'))
      else assert.equal(u.text, ch)
      assert.ok(!HIDDEN.test(u.text.replace(/ /g, '')), `a unit draws a hidden character: ${JSON.stringify(u)}`)
    }
  }
})

const root = fileURLToPath(new URL('../../../../', import.meta.url))
const en = JSON.parse(readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8'))

async function markupOf(recipients, approvalTitle = 'Send an e-mail') {
  const out = await build({
    stdin: { resolveDir: root, loader: 'jsx', contents: `
      import { renderToStaticMarkup } from 'react-dom/server'
      import { RecipientBox } from './src/hud/chat2/rows/RecipientBox.jsx'
      export function render(recipients, title, en) {
        const t = (k, o = {}) => String(en[k] ?? k).replace(/{{(\\w+)}}/g, (_, n) => o[n] ?? '')
        return renderToStaticMarkup(<div data-card="approval"><p>{title}</p><RecipientBox recipients={recipients} t={t} /></div>)
      }` },
    loader: { '.css': 'empty' }, bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', logLevel: 'silent',
    nodePaths: [fileURLToPath(new URL('node_modules', new URL('../../../../', import.meta.url)))],   // the kit's react is the app's
  })
  const mod = { exports: {} }
  new Function('module', 'exports', 'require', out.outputFiles[0].text)(mod, mod.exports, createRequire(import.meta.url))
  return mod.exports.render(recipients, approvalTitle, en)
}

test('2: the real box holds each value exactly, unit by unit, with its label', async () => {
  const recipients = VALUES.map((value, i) => ({ value, source: ['person', 'person_unplain', 'not_in_words'][i % 3] }))
  const html = await markupOf(recipients)
  // each box: from its own marker to the next one (the labels between hold no code point)
  const boxes = html.split('data-testid="chat2-recipient-value"').slice(1).map(chunk => [null, null, chunk])
  assert.equal(boxes.length, VALUES.length)
  for (const s of ['Written by you', 'In your message, but not written plainly', 'Not in your messages']) assert.ok(html.includes(s), s)
  boxes.forEach((m, i) => {
    const cps = [...m[2].matchAll(/data-cp="(\d+)"/g)].map(x => Number(x[1]))
    assert.deepEqual(cps, Array.from(VALUES[i]).map(c => c.codePointAt(0)), JSON.stringify(VALUES[i]))
  })
  assert.equal(await markupOf([]), '<div data-card="approval"><p>Send an e-mail</p></div>')
})

function browserPath() {
  for (const c of [process.env.KALMEX_BROWSER, 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', 'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome']) {
    if (c && existsSync(c)) return c
  }
  return null
}

// the card in the places the person may meet it: a right-to-left page, Hebrew and Arabic words right before the box, a
// paragraph separator and a right-to-left override left open in the text before it, a narrow card that wraps
const CONTEXTS = [
  ['rtl page, Hebrew before', 'rtl', HE + ' ', ''],
  ['rtl page, Arabic before and after', 'rtl', AR + ' ', ' ' + AR],
  ['ltr page, Arabic before', 'ltr', 'call ' + AR + ' ', ''],
  ['rtl page, a paragraph separator before', 'rtl', HE + '\u2029abc \x1c ', ''],
  ['an override left open before', 'auto', '\u202e' + HE + ' ', ''],
]

test('2: in a real browser the drawn order of every box is the order of the bytes sent', async (t) => {
  const exe = browserPath()
  if (!exe) {
    if (process.env.KALMEX_BROWSER_REQUIRED === '1') assert.fail('no browser found, and KALMEX_BROWSER_REQUIRED=1')
    t.skip('no browser on this machine: the drawn order was not measured')
    return
  }
  const { chromium } = await import('playwright-core')
  const recipients = VALUES.map(value => ({ value, source: 'person_unplain' }))
  const box = await markupOf(recipients)
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  try {
    const page = await browser.newPage()
    await page.route('**/*', route => route.abort())            // nothing leaves this machine
    for (const [name, dir, before, after] of CONTEXTS) {
      for (const width of [900, 180]) {
        await page.setContent(`<!doctype html><html dir="${dir === 'auto' ? 'rtl' : dir}"><meta charset="utf-8"><body style="font: 14px sans-serif">
          <div dir="${dir}" style="width:${width}px;white-space:pre-wrap">${before.replace(/</g, '&lt;')}<span id="card">${box}</span>${after}</div></body></html>`)
        const drawn = await page.evaluate(() => [...document.querySelectorAll('[data-testid="chat2-recipient-value"]')].map(v => {
          const units = [...v.children].map((u, i) => { const r = u.getBoundingClientRect(); return { i, cp: Number(u.dataset.cp), x: r.left, y: Math.round(r.top), w: r.width } })
          // drawn order: line by line from the top, left to right on each line (the box is left to right)
          const order = [...units].sort((a, b) => (a.y - b.y) || (a.x - b.x))
          return { value: v.dataset.value, drawn: order.map(u => u.cp), dom: units.map(u => u.cp), zero: units.filter(u => u.w <= 0).map(u => u.cp) }
        }))
        assert.equal(drawn.length, VALUES.length, name)
        drawn.forEach((d, i) => {
          const sent = Array.from(VALUES[i]).map(c => c.codePointAt(0))
          assert.equal(d.value, VALUES[i], `${name}: the box's value`)
          assert.deepEqual(d.drawn, sent, `${name} at ${width}px: drawn ${JSON.stringify(String.fromCodePoint(...d.drawn))} for ${JSON.stringify(VALUES[i])}`)
          assert.deepEqual(d.zero, [], `${name}: a unit drawn with no width in ${JSON.stringify(VALUES[i])}`)
        })
      }
    }
  } finally {
    await browser.close()
  }
})
