// A part beside the chat that fails leaves the chat in place, says so, and comes back (27 Dec 2026: one answer without its steps
// took the whole chat away in a browser test).
import test from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'
import { newParts } from './kitFakes.mjs'

const require = createRequire(import.meta.url)
const out = await build({
  stdin: { resolveDir: fileURLToPath(new URL('.', import.meta.url)), loader: 'js', contents: "export { Beside } from './Beside.jsx'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'],
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /^@kalmex\/ui\/react$/ }, a => ({ path: a.path, namespace: 'fake' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, () => ({ loader: 'js', contents: `import { createElement } from 'react'
      ${newParts}
      export const Button = press, Cluster = box, Hint = ({ children }) => createElement('p', null, children)` }))
  } }],
})
const mod = { exports: {} }
new Function('module', 'exports', 'require', out.outputFiles[0].text)(mod, mod.exports, n => require(n))

test('the chat stays, the place says it, and one press shows the part again', async () => {
  let broken = false
  const Part = () => { if (broken) throw new Error('made up'); return React.createElement('i', null, 'cards') }
  const page = () => React.createElement('main', null, React.createElement('b', null, 'the chat'), React.createElement(mod.exports.Beside, { t: k => k }, React.createElement(Part)))
  const said = console.error; console.error = () => {}
  let ui
  try {
    await act(async () => { ui = create(page()) })
    assert.equal(ui.root.findByType('i').children[0], 'cards')
    broken = true
    await act(async () => { ui.update(page()) })
    assert.equal(ui.root.findByType('b').children[0], 'the chat')
    assert.equal(ui.root.findAllByType('i').length, 0)
    assert.equal(ui.root.findByProps({ role: 'alert' }).findByType('p').children[0], 'hud.chat2.besideFailed')
    broken = false
    await act(async () => { ui.root.findByType('button').props.onClick() })
    assert.equal(ui.root.findByType('i').children[0], 'cards')
  } finally { console.error = said }
})
