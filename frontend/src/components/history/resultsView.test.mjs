import { test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import { createRequire } from 'node:module'
import vm from 'node:vm'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { markdownBlocks, markdownPlain, markdownTitle } from '../../../../packages/kalmex-ui/src/js/markdown.js'
const require = createRequire(import.meta.url)
const bundle = await build({ stdin: { resolveDir: import.meta.dirname, contents: "export * from '../../../../packages/kalmex-ui/src/react/Markdown.jsx'; export { ListLink } from '../../../../packages/kalmex-ui/src/react/DocumentParts.jsx'" }, bundle: true, write: false, platform: 'node', format: 'cjs', external: ['react', 'react-dom'] })
const context = { module: { exports: {} }, require, URL }; context.exports = context.module.exports
vm.runInNewContext(bundle.outputFiles[0].text, context)
const { Markdown, ListLink } = context.module.exports
const render = text => renderToStaticMarkup(React.createElement(Markdown, { text }))
const fixture = '## 1. Tariffs\n\nValid until **31 Dec 2026**.\n\n| Capacity band | ILS/kWh |\n|:---|---:|\n| Up to 15 kW | 0.48 |\n\nCheck these points. - Confirm capacity. - Compare the tariff.\n\n### Next steps\n1. Review\n2. Approve\n\nhttps://www.example.com/very/long/path'

test('stored report becomes headings, aligned table, unordered and ordered lists, and short source links', () => {
  const html = render(fixture)
  for (const tag of ['h2', 'h3', 'table', 'thead', 'th', 'tbody', 'ul', 'ol', 'li', 'strong']) assert.match(html, new RegExp(`<${tag}[ >]`))
  assert.match(html, /text-align:end/)
  assert.match(html, />example\.com<span class="k-link__out">/)
  assert.doesNotMatch(html.replace(/<[^>]*>/g, ''), /[#*|]/)
  assert.equal(markdownTitle(fixture, 'Saved report'), '1. Tariffs')
  assert.doesNotMatch(markdownPlain(fixture), /[#*|]/)
})
test('HTML, event attributes and javascript URLs stay inert text', () => {
  const html = render('<script>globalThis.executed=true</script>\n<img src=x onerror="alert(1)">\n[Run](javascript:alert(1))')
  assert.doesNotMatch(html, /<script|<img|href="javascript:/)
  assert.match(html, /&lt;script&gt;/)
  assert.match(html, /onerror=/)
  assert.match(html, /javascript:alert/)
})
test('quotes and fenced code remain readable without interpreting their contents', () => {
  const html = render('> A *quoted* point.\n\n```html\n<script>test()</script>\n- not a list\n```')
  assert.match(html, /<blockquote[^>]*>/); assert.match(html, /<em>quoted<\/em>/)
  assert.match(html, /<pre[^>]*><code>&lt;script&gt;/)
  assert.equal(markdownBlocks('Keep 5 - 7 days.')[0].text, 'Keep 5 - 7 days.')
})

test('inline code and link captions are excluded from flattened-list repair', () => {
  assert.equal(markdownBlocks('Use `done. - still code` here.').length, 1)
  assert.equal(markdownBlocks('[Done. - next](https://example.com)').length, 1)
})

test('history rows have native link semantics and a stable address', () => {
  const html = renderToStaticMarkup(React.createElement(ListLink, { href: '/history?result=r1', title: 'Tariffs', meta: 'Today' }))
  assert.match(html, /^<a /)
  assert.match(html, /href="\/history\?result=r1"/)
  assert.doesNotMatch(html, /display:contents/)
})

// Union of the former panel and card renderers, plus the required six heading levels.
const compatibility = [
  ...Array.from({ length: 6 }, (_, i) => [`heading ${i + 1}`, '#'.repeat(i + 1) + ' Heading', new RegExp(`<h${Math.min(3, i + 1)}>Heading</h`)]),
  ...['---', '***', '___', '-*-', '- - -', '* * *', '_ _ _'].map(rule => [`rule ${rule}`, rule, /<hr\/>/]),
  ...['-', '*', '+', '•'].map(mark => [`bullet ${mark}`, `${mark}\tFirst\n${mark} Second`, /<ul><li>First<\/li><li>Second<\/li><\/ul>/]),
  ...['1.', '1)'].map(mark => [`numbered ${mark}`, `${mark} First`, /<ol start="1"><li>First<\/li><\/ol>/]),
  ['bold stars', '**Strong**', /<strong>Strong<\/strong>/],
  ['bold underscores', '__Strong__', /<strong>Strong<\/strong>/],
  ['bold italic', '***Both***', /<strong><em>Both<\/em><\/strong>/],
  ['italic', '*Emphasis*', /<em>Emphasis<\/em>/],
  ['inline code', '`***literal***`', /<code[^>]*>\*\*\*literal\*\*\*<\/code>/],
  ['link', '[Site](https://example.com/page)', /href="https:\/\/example.com\/page"/],
  ['a price inside a link stays, as plain words', '| Price |\n|---|\n| [\u20aa5,289](https://www.zap.co.il/a) |', />\u20aa5,289 \(<a[^>]*>zap\.co\.il</],
  ['a caption that only names the site is said once', 'See [Tom\u2019s Guide](https://www.tomsguide.com/a).', /See <a[^>]*>tomsguide\.com</],
  ['a caption can not name another site', 'Go to [paypal.com](https://evil.example/a).', /Go to <a[^>]*>evil\.example</],
  ['plain URL', 'https://example.com/page', />example\.com<span class="k-link__out">/],
  ['quote', '> First\n> Second', /<blockquote[^>]*>First\nSecond<\/blockquote>/],
  ['fence', '```js\n**literal**\n```', /<pre[^>]*><code>\*\*literal\*\*<\/code><\/pre>/],
  ['unclosed fence', '```\nplain', /<pre[^>]*><code>plain<\/code><\/pre>/],
  ['paragraphs', 'First\n\nSecond', /<p>First<\/p><p>Second<\/p>/],
  ['line break', 'First\nSecond', /<p>First\nSecond<\/p>/],
  ['HTML text', '<b>literal</b>', /&lt;b&gt;literal&lt;\/b&gt;/],
  ['table previously discarded by panel', '| A | B |\n|---|---|\n| X | Y |', /<table>/],
]
for (const [name, input, expected] of compatibility) test(`compatibility: ${name}`, () => assert.match(render(input), expected))

test('unsafe destination schemes never become anchors, including a tab inside the scheme', () => {
  for (const href of ['java\tscript:alert(1)', 'JaVaScRiPt:alert(1)', ' javascript:alert(1)', 'javascript&#58;alert(1)', 'javascript&colon;alert(1)', 'data:text/html,test', 'vbscript:msgbox(1)', '//evil.example/path']) {
    assert.doesNotMatch(render(`[Run](${href})`), /<a\b/, href)
  }
})
