// Test 7: the kit's parts on the HUD are the kit's, exactly. The copied HUD keeps its own look, but its
// base font and resets must never reach a kit part: the welcome window (its title, text, More
// button and main action) is compared, computed style by computed style, with the same markup on a page
// that has only the kit's own CSS. Then every kit text on the HUD (windows and notices) is measured
// against what is really drawn behind it: at least 4.5 to 1.
import { test, expect } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { newPerson, welcome, shot } from './helpers.mjs'

const KIT = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'packages', 'kalmex-ui', 'src')
const css = (file) => readFileSync(join(KIT, file), 'utf8').replace(/^@import "\.\/([\w-]+\.css)";$/gm, (_, name) => css(name))
const KIT_CSS = css('tokens.css') + '\n' + css('kit.css')

test.beforeEach(async ({}, info) => {
  test.skip(info.project.name === 'phone-webkit', 'the HUD is the computer screen; a phone starts on a kit page')
})

// the parts of a kit window, and the computed styles that make its type, color and buttons
const PARTS = {
  window: 'section.k-win',
  title: '.k-win__handle .k-label',
  text: '.k-win__body .k-text',
  more: '[data-k-more]',
  'more inside': '[data-k-more] > .k-in',
  'main action': '.k-btn--main',
  'main action inside': '.k-btn--main > .k-in'
}
const PROPS = ['font-family', 'font-weight', 'font-size', 'line-height', 'letter-spacing', 'font-style', 'text-transform', 'color',
  'text-align', 'padding-top', 'padding-right', 'padding-bottom', 'padding-left', 'margin-top', 'margin-bottom', 'min-height',
  'border-top-width', 'border-top-style', 'border-top-left-radius', 'background-color', 'background-image', 'display', 'gap', 'box-sizing', 'cursor']

function stylesOf({ parts, props }) {
  const root = document.querySelector('[data-testid="empty-workspace"]')
  return Object.fromEntries(Object.entries(parts).map(([name, sel]) => {
    const el = root && root.querySelector(sel)
    if (!el) return [name, null]
    const cs = getComputedStyle(el)
    // the window box's own min-height is set by the column it sits in (a grid cell that may shrink and
    // scroll), not by the kit, so it is left out for that one box
    return [name, Object.fromEntries(props.filter((p) => !(name === 'window' && p === 'min-height')).map((p) => [p, cs.getPropertyValue(p)]))]
  }))
}

/** The same window markup on a page with only the kit's CSS and the same kit settings on <html>. */
async function onKitPage(page) {
  const { html, attrs } = await page.evaluate(() => ({
    html: document.querySelector('[data-testid="empty-workspace"]').outerHTML,
    attrs: [...document.documentElement.attributes].filter((a) => a.name !== 'class').map((a) => [a.name, a.value])
  }))
  const ref = await page.context().newPage()
  const at = attrs.map(([n, v]) => ` ${n}="${v.replace(/"/g, '&quot;')}"`).join('')
  await ref.setContent(`<!doctype html><html${at}><head><meta charset="utf-8"><style>${KIT_CSS}</style></head><body class="k-stage">${html}</body></html>`)
  return ref
}

async function compareWithKit(page, label) {
  const hud = await page.evaluate(stylesOf, { parts: PARTS, props: PROPS })
  const ref = await onKitPage(page)
  const kit = await ref.evaluate(stylesOf, { parts: PARTS, props: PROPS })
  await ref.close()
  for (const name of Object.keys(PARTS)) {
    expect(hud[name], `${label}: ${name} on the HUD`).not.toBeNull()
    expect(hud[name], `${label}: ${name}, HUD page vs the kit's own page`).toEqual(kit[name])
  }
  return hud
}

/** Every kit text inside the given parts, against the pixels really drawn behind it. */
async function kitTextContrast(page, roots) {
  const items = await page.evaluate((roots) => {
    const out = []
    for (const root of document.querySelectorAll(roots.join(','))) {
      for (const el of [root, ...root.querySelectorAll('*')]) {
        if (![...el.childNodes].some((n) => n.nodeType === 3 && n.nodeValue.trim())) continue
        const cs = getComputedStyle(el)
        if (cs.visibility === 'hidden' || cs.display === 'none' || el.closest('[hidden]')) continue
        const range = document.createRange()
        range.selectNodeContents(el)
        const b = range.getBoundingClientRect()
        if (b.width < 2 || b.height < 2) continue
        out.push({ text: el.textContent.trim().slice(0, 40), color: cs.color, box: [b.left, b.top, b.width, b.height] })
      }
    }
    return out
  }, roots)
  // the same screen with the kit's text made invisible: what is behind each letter
  const hide = await page.addStyleTag({ content: `${roots.map((r) => `${r}, ${r} *`).join(', ')} { color: transparent !important; -webkit-text-fill-color: transparent !important; text-shadow: none !important; }` })
  await page.waitForTimeout(150)
  const png = await page.screenshot()
  await hide.evaluate((n) => n.remove())
  return page.evaluate(async ({ items, src }) => {
    const img = new Image(); img.src = src; await img.decode()
    const c = document.createElement('canvas'); c.width = img.width; c.height = img.height
    const x = c.getContext('2d'); x.drawImage(img, 0, 0)
    const scale = img.width / innerWidth
    const lin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }
    const lum = (r, g, b) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    const probe = document.createElement('canvas').getContext('2d')
    const rgbOf = (css) => { probe.fillStyle = '#000'; probe.fillStyle = css; probe.fillRect(0, 0, 1, 1); return [...probe.getImageData(0, 0, 1, 1).data] }
    return items.map(({ text, color, box }) => {
      const [r, g, b, a] = rgbOf(color)
      const L = lum(r, g, b)
      const d = x.getImageData(Math.floor(box[0] * scale), Math.floor(box[1] * scale), Math.max(1, Math.ceil(box[2] * scale)), Math.max(1, Math.ceil(box[3] * scale))).data
      const ratios = []
      for (let i = 0; i < d.length; i += 4) {
        const l = lum(d[i], d[i + 1], d[i + 2])
        ratios.push((Math.max(L, l) + 0.05) / (Math.min(L, l) + 0.05))
      }
      ratios.sort((p, q) => p - q)
      // the worst 5% of the background behind the letters (a stray spark of edge light is not the background)
      return { text, alpha: a, ratio: Math.round(ratios[Math.floor(ratios.length * 0.05)] * 100) / 100 }
    })
  }, { items, src: `data:image/png;base64,${png.toString('base64')}` })
}

test('a kit window on the HUD renders exactly as on the kit\'s own page, and the HUD keeps its own look', async ({ page }, info) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await newPerson(page)
  await welcome(page)
  const hud = await compareWithKit(page, 'hud')
  // the kit's type, not the copied page's: Sora 300 text, the kit's body color, the main action's own type
  expect(hud.text['font-family']).toMatch(/Sora/)
  expect(hud.text['font-weight']).toBe('300')
  expect(hud['main action']['font-family']).toMatch(/Sora/)
  // the HUD itself keeps its own base: Inter 400 at 16 / 24
  const base = await page.evaluate(() => { const cs = getComputedStyle(document.querySelector('[data-hud="root"]')); return [cs.fontFamily, cs.fontWeight, cs.fontSize, cs.lineHeight] })
  expect(base[0]).toMatch(/^"?Inter/)
  expect(base.slice(1)).toEqual(['400', '16px', '24px'])
  await shot(page, `${info.project.name}-7-kit-window`)
})

test('every kit text on the HUD reaches 4.5 to 1 against what is behind it', async ({ page }, info) => {
  test.skip(info.project.name !== 'chrome', 'measured on the pixels in Chrome')
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await newPerson(page)
  const report = {}
  const card = await welcome(page)
  await card.locator('[data-k-more]').click()                                  // its More text too
  await page.waitForTimeout(900)
  report.welcome = await kitTextContrast(page, ['.hud-windows'])
  await shot(page, `${info.project.name}-7-contrast`)
  await page.getByTestId('work-launcher').click()                              // the work center takes its place
  await expect(page.locator('[data-hud="work-window"]')).toBeVisible()
  await page.waitForTimeout(900)
  report.work = await kitTextContrast(page, ['.hud-windows'])
  // a kit notice over the chat: the connection is gone
  await page.goto('/chat')
  await expect(page.getByTestId('chat2-input')).toBeVisible()
  await expect(page.locator('[data-entrance-part="core"] canvas')).toBeVisible()   // the last file of the screen is loaded
  await page.context().setOffline(true)
  await expect(page.locator('.k-toast.is-on')).toBeVisible()
  await page.waitForTimeout(500)
  report.notice = await kitTextContrast(page, ['.k-toast.is-on'])
  console.log(JSON.stringify(report))
  for (const [where, items] of Object.entries(report)) {
    expect(items.length, `${where}: kit texts found`).toBeGreaterThan(0)
    for (const it of items) expect(it.ratio, `${where}: "${it.text}"`).toBeGreaterThanOrEqual(4.5)
  }
})

