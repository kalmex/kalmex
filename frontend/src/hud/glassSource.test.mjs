// The glass comes from the kit only (DESIGN-BUILD): no screen writes the glass's values or shapes the glass
// surfaces (the message box, the chat cards, the approval card) itself. Any such value outside
// packages/kalmex-ui is a second source that drifts from the approved one.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, extname, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const SRC = fileURLToPath(new URL('..', import.meta.url))
const files = (dir, out = []) => {
  for (const n of readdirSync(dir)) {
    const p = join(dir, n)
    if (statSync(p).isDirectory()) files(p, out)
    else if (['.css', '.js', '.jsx'].includes(extname(p)) && !p.endsWith('.test.mjs')) out.push(p)
  }
  return out
}
const strip = code => code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '')
// the approved glass's own values (tokens.css, block "Glass (approved 16 Nov 2026)")
const VALUES = [/blur\(\s*22px\s*\)/, /saturate\(\s*150%\s*\)/, /150,\s*215,\s*240/, /80,\s*160,\s*200/, /40,\s*105,\s*145/,
  /235,\s*250,\s*255/, /225,\s*248,\s*255/, /170,\s*225,\s*250/, /0,\s*4,\s*12,\s*\.55/]
const SURFACE = /\[data-hud="composer"\]|\.k-glass|\[data-card/
const SHAPE = /\b(border-radius|backdrop-filter|-webkit-backdrop-filter|clip-path|background(-image|-color)?|mask)\s*:/
const SHAPE_JS = /\b(borderRadius|backdropFilter|WebkitBackdropFilter|clipPath|background(Image|Color)?)\s*:/

export function glassOutsideKit(entries) {
  const found = []
  for (const [file, text] of entries) {
    const code = strip(text)
    code.split('\n').forEach((line, i) => {
      for (const v of VALUES) if (v.test(line)) found.push(`${file}:${i + 1}: glass value ${v.source}`)
      if (/\bk-glass\b|data-hud="composer"/.test(line) && SHAPE_JS.test(line)) found.push(`${file}:${i + 1}: inline glass shape`)
    })
    if (file.endsWith('.css')) for (const m of code.matchAll(/([^{}]+)\{([^}]*)\}/g)) {
      const selector = m[1].trim(), body = m[2]
      if (SURFACE.test(selector) && SHAPE.test(body)) found.push(`${file}: ${selector} { ${body.trim().slice(0, 60)} }`)
    }
  }
  return found
}

test('no glass value and no glass shape outside the kit', () => {
  const entries = files(SRC).map(f => [relative(SRC, f).replace(/\\/g, '/'), readFileSync(f, 'utf8')])
  assert.deepEqual(glassOutsideKit(entries), [])
})

test('the guard sees a glass radius or blur written in a screen stylesheet or inline', () => {
  assert.equal(glassOutsideKit([['hud/chat/chat.css', '[data-hud="composer"] { border-radius: 20px; backdrop-filter: blur(22px) saturate(150%); }']]).length, 3)
  assert.equal(glassOutsideKit([['hud/x.jsx', '<div className="k-glass" style={{ borderRadius: 22 }} />']]).length, 1)
  assert.equal(glassOutsideKit([['hud/x.css', '.card { background: linear-gradient(rgba(150,215,240,.17), rgba(40,105,145,.2)) }']]).length, 2)
  assert.deepEqual(glassOutsideKit([['hud/chat/chat.css', '[data-hud="composer"] textarea { min-width: 0; }']]), [])
})

test('gold glass is for a pending approval only (a question card or a decided approval is cyan glass)', () => {
  const asks = []
  for (const f of files(SRC)) {
    const code = strip(readFileSync(f, 'utf8'))
    for (const line of code.split('\n')) if (/glass=(\{[^}]*'gold'|"gold")/.test(line)) asks.push(`${relative(SRC, f).split('\\').join('/')}:${line.trim().slice(0, 240)}`)
  }
  assert.deepEqual(asks, [])
  // S28 - CHAT-EXCHANGE-WINDOW: one glass window per exchange, drawn by the kit's Exchange; it turns gold (its tone) only
  // while an approval or a plan in it waits for a decision. No part inside it draws glass of its own.
  const tones = []
  for (const f of files(SRC)) {
    const code = strip(readFileSync(f, 'utf8'))
    for (const line of code.split('\n')) if (/\btone=\{[^}]*'gold'/.test(line)) tones.push(`${relative(SRC, f).split('\\').join('/')}:${line.trim()}`)
  }
  assert.equal(tones.length, 1, tones.join('\n'))
  assert.ok(tones[0].startsWith('hud/chat2/rows/RequestRow.jsx') && tones[0].includes("tone={asking ? 'gold' : undefined}"), tones[0])
  assert.match(readFileSync(join(SRC, 'hud/chat2/rows/RequestRow.jsx'), 'utf8'), /const asking = approvals\.length > 0/,
    'chat2: gold while an open approval waits')
})
