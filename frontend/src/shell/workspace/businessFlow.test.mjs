// The business lifecycle's screens: a person with no business gets the orb page that asks for one,
// and the server's "last business" refusal is the centered pop-up. The client's own flow is in backend.test.mjs;
// the database's rules are in db/tests/test_business_lifecycle.py.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const read = (name) => readFileSync(join(HERE, name), 'utf8')
const locale = (l) => JSON.parse(readFileSync(join(HERE, '..', 'i18n', 'locales', `${l}.json`), 'utf8'))
const between = (text, from, to) => text.slice(text.indexOf(from), text.indexOf(to, text.indexOf(from)))

test('no business: the orb page asks for one, with a name field and Create', () => {
  const screen = between(read('WorkspaceGate.jsx'), 'function Onboarding', 'export function WorkspaceGate')
  assert.match(screen, /<AuthScreen /, 'the same orb page as the sign-in screens')
  assert.match(screen, /releaseOrbBridge\(\)/, 'the hand-over cover of the log-in lifts')
  assert.match(screen, /createBusiness\(name\)/, 'only the Create button makes a business')
  assert.match(screen, /data-testid="no-business"/)
})

test('the no-business words say what happened, in English and Hebrew', () => {
  const en = locale('en'), he = locale('he')
  assert.equal(en['ws.gate.nameTitle'], 'Create your business')
  assert.match(en['ws.gate.nameLead'], /no business/)
  assert.ok(he['ws.gate.nameTitle'] && he['ws.gate.nameTitle'] !== en['ws.gate.nameTitle'])
  assert.ok(he['ws.gate.nameLead'] && he['ws.gate.nameLead'] !== en['ws.gate.nameLead'])
})

test('the last-business refusal is the centered pop-up, in English and Hebrew', () => {
  const dialog = between(read('BusinessWindows.jsx'), 'function DeleteBusinessDialog', 'function ErrorDialog')
  assert.match(dialog, /err\.code === 'last_business'/)
  assert.match(dialog, /<ErrorDialog refused=\{refused\}/)
  const en = locale('en'), he = locale('he')
  assert.match(en['ws.biz.lastBusiness'], /only business/)
  assert.ok(he['ws.biz.lastBusiness'] && he['ws.biz.lastBusiness'] !== en['ws.biz.lastBusiness'])
})

test('the only business is offered no delete: only a rename', () => {
  const window_ = read('BusinessWindows.jsx')
  assert.match(window_, /extra: all\.length < 2\s*\n?\s*\? \(canManage\(w\.role\) \? \{ icon: RENAME_ICON/)
})
