// The screens before sign-in on a self-hosted installation: a closed sign-up says so, a reset that cannot be mailed
// names the command, and "this was not me" says what happened to the address.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { runInNewContext } from 'node:vm'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const words = JSON.parse(readFileSync(new URL('../i18n/locales/en.json', import.meta.url)))
const t = (key, values = {}) => (words[key] || key).replace(/\{\{(\w+)\}\}/g, (_, name) => values[name] ?? '')
const hooks = {
  'AuthProvider.jsx': 'export const useAuth = () => ({ auth, status })',
  'WorkspaceProvider.jsx': 'export const useWorkspace = () => workspace',
  'config.js': 'export const config = { selfHost }',
  'SocialSignIn.jsx': 'export const SocialButtons = ({ children }) => children',
  'index.js': 'export const enabledLanguages = () => [{ code: "en", native: "English" }]; export const languageOf = () => null; export const saveLanguage = () => {}',
  'react-i18next': 'export const useTranslation = () => ({ t, i18n: { language: "en" } })',
  'react-router-dom': 'export const useNavigate = () => navigate; export const Outlet = () => null; export const useSearchParams = () => [new URLSearchParams()]; export const useLocation = () => ({})',
}

async function screen(file, name, { selfHost = true, answers = {}, signUp, hash = '', status = 'out', went = [] } = {}) {
  const real = file === 'SocialSignIn.jsx'
  const { outputFiles } = await build({
    entryPoints: [fileURLToPath(new URL('./' + file, import.meta.url))], bundle: true, write: false, format: 'cjs',
    platform: 'node', jsx: 'automatic', loader: { '.css': 'empty' }, external: ['react', 'react/jsx-runtime', 'react-dom'],
    plugins: [{ name: 'hooks', setup(b) {
      b.onResolve({ filter: /AuthProvider\.jsx$|WorkspaceProvider\.jsx$|shell\/config\.js$|\.\.\/config\.js$|SocialSignIn\.jsx$|i18n\/index\.js$|^react-i18next$|^react-router-dom$/ },
        ({ path, kind }) => kind === 'entry-point' || (real && path.endsWith('SocialSignIn.jsx')) ? undefined : { path: path.split('/').pop(), namespace: 'hook' })
      b.onLoad({ filter: /.*/, namespace: 'hook' }, ({ path }) => ({ contents: hooks[path] }))
    } }],
  })
  const asked = []
  const workspace = { backend: { async request(path, init) {
    asked.push([path, init])
    const body = typeof answers[path] === 'function' ? answers[path]() : answers[path]
    return { ok: Boolean(body), json: async () => body }
  } } }
  const module = { exports: {} }
  const location = { hash, search: '', pathname: '/', origin: 'http://localhost' }
  const context = { module, exports: module.exports, require: createRequire(import.meta.url), console, setTimeout, clearTimeout, URLSearchParams,
    Intl, URL, location, history: { replaceState() {}, state: null }, navigator: { language: 'en' }, performance, t, selfHost, workspace,
    navigate(to) { went.push(to) }, status, auth: { signUp, signOut() {}, async providers() { return {} } }, matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }) }
  context.globalThis = context
  context.window = context
  runInNewContext(outputFiles[0].text, context)
  let view
  await act(async () => { view = create(React.createElement(module.exports[name]), { createNodeMock: () => null }) })
  return { asked, text: () => JSON.stringify(view.toJSON()), root: view.root, view }
}

test('a closed sign-up shows no form and says why', async () => {
  const s = await screen('SignUp.jsx', 'default', { answers: { '/account/entry': { sign_up: false, reset_mail: false } } })
  assert.ok(s.text().includes(words['auth.signup.closedTitle']) && s.text().includes(words['auth.signup.closedBody']))
  assert.equal(s.root.findAllByType('input').length, 0)
})

test('an open installation and an answer that never came show the form', async () => {
  for (const answers of [{ '/account/entry': { sign_up: true, reset_mail: true } }, {}]) {
    const s = await screen('SignUp.jsx', 'default', { answers })
    assert.ok(s.root.findAllByType('input').length >= 4)
  }
})

test('a hosted Kalmex asks nothing', async () => {
  const s = await screen('SignUp.jsx', 'default', { selfHost: false })
  assert.equal(s.asked.length, 0)
  assert.ok(s.root.findAllByType('input').length >= 4)
})

test('the password page takes a signed-in person back to where they were, anyone else to the login', async () => {
  const answers = { '/account/entry': { sign_up: false, reset_mail: false, reset_command: 'docker exec -it 0123456789ab kalmex-password' } }
  for (const [status, word, to] of [['in', 'kit.window.back', -1], ['out', 'auth.reset.back', '/login']]) {
    const went = [], s = await screen('ResetRequest.jsx', 'default', { answers, status, went })
    const said = (node) => typeof node === 'string' ? node : node.children.map(said).join('')
    const back = s.root.findAllByType('button').find((b) => said(b) === words[word])
    await act(async () => back.props.onClick({}))
    assert.deepEqual(went, [to], status)
  }
})

test('without mail the reset screen names the command and sends nobody to an inbox', async () => {
  const s = await screen('ResetRequest.jsx', 'default', { answers: { '/account/entry': { sign_up: false, reset_mail: false } } })
  assert.ok(s.text().includes('sh ./kalmex reset-password') && s.text().includes('kalmex.cmd reset-password'))
  assert.equal(s.root.findAllByType('input').length, 0)
  assert.ok((await screen('ResetRequest.jsx', 'default', { answers: { '/account/entry': { sign_up: false, reset_mail: true } } })).root.findAllByType('input').length === 1)
})

for (const [address, line, button] of [['restored', 'sec.notMe.restored', true], ['unchanged', 'sec.notMe.done', true], ['taken', 'sec.notMe.taken', false]]) {
  test(`"this was not me" with the address ${address}`, async () => {
    const s = await screen('SocialSignIn.jsx', 'NotMe', { hash: '#alert=' + 'a'.repeat(64), answers: { '/account/not-me': { ok: true, address } } })
    const said = (n) => (typeof n === 'string' ? n : n.children.map(said).join(''))
    const press = s.root.findAll((n) => n.type === 'button' && n.props.onClick && said(n).includes(words['sec.notMe.submit']))
    await act(async () => { await press[0].props.onClick({ preventDefault() {} }) })
    assert.ok(s.text().includes(words[line]), s.text().slice(0, 600))
    assert.equal(s.text().includes(words['sec.notMe.newPassword']), button)
  })
}
