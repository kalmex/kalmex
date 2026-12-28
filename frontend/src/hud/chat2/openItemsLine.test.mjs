// The open items line tells its dates by the clock of the business, not by that of the browser: when it was dismissed, and
// how many calendar days an item waits.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'

process.env.TZ = 'UTC'                      // the browser's clock; the business is thirteen hours ahead of it
const require = createRequire(import.meta.url)
const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'))
const out = await build({
  stdin: { resolveDir: fileURLToPath(new URL('../../..', import.meta.url)), loader: 'js', contents:
    "export { OpenItemsLine } from './src/hud/chat2/rows/OpenItemsLine.jsx'; export { setLocaleSettings } from './src/lib/format.js'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'], logLevel: 'silent',
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /^@kalmex\/ui\/react$|lib\/kit\.js$|StatusLine\.jsx$/ }, a => ({ path: a.path, namespace: 'fake' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, () => ({ loader: 'js', contents: `import { createElement } from 'react'
      const part = tag => ({ children, ...rest }) => createElement(tag, rest.href ? { href: rest.href } : null, children)
      export const Cluster = part('div'), Data = part('bdi'), Hint = part('p'), Button = part('button'), IconButton = part('button'),
        DocumentLink = part('a'), StatusLine = part('div')` }))
  } }],
})
const mod = { exports: {} }
new Function('module', 'exports', 'require', out.outputFiles[0].text)(mod, mod.exports, n => require(n))
const { OpenItemsLine, setLocaleSettings } = mod.exports
const t = (k, o = {}) => String(en[k] ?? k).replace(/{{(\w+)}}/g, (_, n) => o[n] ?? '')
const textOf = n => (typeof n === 'string' ? n : [n].flat().map(x => (typeof x === 'string' ? x : (x.children || []).map(textOf).join(''))).join(''))

function line(now, item) {
  const real = Date.now
  Date.now = () => Date.parse(now)
  const RealDate = Date
  globalThis.Date = class extends RealDate { constructor(...a) { super(...(a.length ? a : [RealDate.parse(now)])) } }
  try {
    let ui
    act(() => { ui = create(React.createElement(OpenItemsLine, { t, line: { more: 0, items: [
      { id: 'a', chat_id: 'c', request_id: 'r', kind: 'approval', title: 'Email to Dana', status: 'waiting', ...item }] } })) })
    return textOf(ui.toJSON())
  } finally { globalThis.Date = RealDate; RealDate.now = real }
}

test('the time it was dismissed is told on the clock of the business', () => {
  setLocaleSettings({ timezone: 'Pacific/Auckland', language: 'en' })
  assert.match(line('2026-12-24T20:00:00Z', { since_at: '2026-12-24T01:00:00Z', dismissed_at: '2026-12-24T12:30:00Z' }),
    /Dismissed .*25 Dec.* 01:30|Dismissed .*Dec 25.* 01:30/)
})

test('how long it waits is counted in days of the business, not in blocks of 24 hours', () => {
  setLocaleSettings({ timezone: 'Pacific/Auckland', language: 'en' })
  // 23:00 on the 24th and 08:00 on the 25th in Auckland: nine hours, and it is since yesterday
  assert.match(line('2026-12-24T19:00:00Z', { since_at: '2026-12-24T10:00:00Z' }), /Email to Dana \(yesterday\)/)
  // 01:00 and 23:00 of one day there, two days on the browser's clock
  assert.match(line('2026-12-25T10:00:00Z', { since_at: '2026-12-24T12:00:00Z' }), /Email to Dana \(today\)/)
})
