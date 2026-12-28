// The Facts window's client (feature 3.2, S15 rebuilt on the agent runtime): every request goes through the shell's
// backend client; a failed forget is said as failed (nothing was removed), never as not found; the window explains
// when the business keeps facts; members never get the "shared" view.
import { refusalOf } from '../backend/refusal.js'
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { WAITING_FOR_THE_LANGUAGE_SYSTEM } from '../i18n/englishOnly.js'
import { createFactsClient, viewsFor, chipOf, datesOf, originOf, reasonKey, groupByPerson, correctionKey,
  modeKey } from './factsClient.js'

function fakeBackend(answers = {}) {
  const calls = []
  return {
    calls,
    async request(path, init = {}) {
      calls.push({ path, method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : null })
      const [status, body] = answers[`${init.method || 'GET'} ${path.split('?')[0]}`] || [200, { ok: true }]
      return { ok: status < 400, status, json: async () => body }
    }
  }
}

test('the client reads and changes facts through the backend client', async () => {
  const backend = fakeBackend({ 'GET /facts': [200, { facts: [], mode: 'automatic' }] })
  const c = createFactsClient({ backend })
  await c.list('mine', 20)
  await c.correct('f 1', { value: ' 45 ILS ', valid_from: '2026-12-01' })
  await c.forget('f1')
  await c.confirm('f1')
  await c.restore('f1', 'f2')
  await c.preview('f1')
  await c.erase('f1', 'confirmed-scope')
  assert.deepEqual(backend.calls[6].body, { mark: 'confirmed-scope' })
  assert.deepEqual(backend.calls[4].body, { replace: 'f2' })
  assert.deepEqual(backend.calls.map((x) => `${x.method} ${x.path}`), [
    'GET /facts?view=mine&offset=20', 'POST /facts/f%201/correct', 'POST /facts/f1/forget', 'POST /facts/f1/confirm',
    'POST /facts/f1/restore', 'GET /facts/f1?preview=true', 'POST /facts/f1/erase'])
  assert.deepEqual(backend.calls[1].body, { value: '45 ILS', valid_from: '2026-12-01' })
})

test('a failed forget is said as failed, never as not found or done', async () => {
  const backend = fakeBackend({ 'POST /facts/f1/forget': [500, { detail: { code: 'forget_failed', detail: 'nothing was removed' } }] })
  const c = createFactsClient({ backend })
  // the Facts window's refusals, through the shared selection with the window's own lines for the not-found and role codes
  const said = (e) => refusalOf((k) => k, e, 'ws.facts.failed', { codes: { unavailable: 'chat.outcome.unavailable', not_found: 'chat.outcome.unavailable', role_required: 'ws.facts.notAllowed' } }).key
  await assert.rejects(c.forget('f1'), (e) => e.status === 500 && e.code === 'forget_failed' && said(e) === 'ws.facts.forgetFailed')
  assert.equal(said({ status: 404, code: 'not_found' }), 'chat.outcome.unavailable')
  assert.equal(said({ status: 403, code: 'role_required' }), 'ws.facts.notAllowed')
  assert.equal(said(new Error('x')), 'ws.facts.failed')
})

test('an expired forget asks the person to start again', async () => {
  const backend = fakeBackend({
    'POST /facts/f1/forget': [409, { detail: { code: 'forget_expired', detail: 'Start the forget again.' } }]
  })
  const c = createFactsClient({ backend })
  await assert.rejects(c.forget('f1'), (e) => e.status === 409 && e.code === 'forget_expired'
    && refusalOf((k) => k, e, 'ws.facts.failed', { codes: { unavailable: 'chat.outcome.unavailable', not_found: 'chat.outcome.unavailable', role_required: 'ws.facts.notAllowed' } }).key === 'ws.facts.forgetFailed')
})

test('the window says how the business keeps facts', () => {
  assert.equal(modeKey('when_asked'), 'ws.facts.mode.whenAsked')
  assert.equal(modeKey('automatic'), 'ws.facts.mode.automatic')
  assert.equal(modeKey('off'), '')
})

test('members never get the shared view; owners and admins do', () => {
  assert.deepEqual(viewsFor('member'), ['business', 'mine', 'waiting'])
  assert.deepEqual(viewsFor('admin'), ['business', 'mine', 'shared', 'waiting'])
  assert.deepEqual(viewsFor('owner'), ['business', 'mine', 'shared', 'waiting'])
})

test('chips, dates, reasons and origins', () => {
  assert.deepEqual(chipOf({ status: 'active', in_force: 'now' }), { state: 'done', key: 'ws.facts.state.now' })
  assert.deepEqual(chipOf({ status: 'active', in_force: 'later' }), { state: 'info', key: 'ws.facts.state.later' })
  assert.deepEqual(chipOf({ status: 'unconfirmed' }), { state: 'needs', key: 'ws.facts.state.no' })
  assert.deepEqual(datesOf({ valid_from: '2026-12-01', valid_until: '2026-12-20' }),
    { key: 'ws.facts.dates.between', from: '2026-12-01', until: '2026-12-20' })
  assert.equal(datesOf({}), null)
  assert.equal(reasonKey('pasted'), 'ws.facts.reason.pasted')
  assert.equal(reasonKey('toString'), '')
  const o = originOf({ origin: { kind: 'pasted', quote: 'Delivery is on Tuesdays', said_at: 'T', by: { name: 'Noa', role: 'boss' } },
    corrects: { said_at: 'E' } })
  assert.deepEqual(o, { quote: 'Delivery is on Tuesdays', who: 'Noa', role: 'member', howKey: 'ws.facts.how.pasted',
    when: 'T', confirmedAt: '', corrected: 'E' })
  assert.equal(correctionKey({ status: 'active' }), 'ws.facts.saved')
  assert.equal(correctionKey({ status: 'unconfirmed' }), 'ws.facts.savedWaiting')
  assert.deepEqual(groupByPerson([{ id: 1, person_name: 'Tal' }, { id: 2, person_name: 'Ada' }, { id: 3, person_name: 'Tal' }])
    .map((g) => [g.name, g.facts.length]), [['Ada', 1], ['Tal', 2]])
})

test('every text of the window is in both languages', () => {
  const read = (lang) => JSON.parse(readFileSync(new URL(`../i18n/locales/${lang}.json`, import.meta.url), 'utf8'))
  const en = read('en'), he = read('he')
  const window = readFileSync(new URL('./FactsWindow.jsx', import.meta.url), 'utf8') +
    readFileSync(new URL('./FactReview.jsx', import.meta.url), 'utf8') +
    readFileSync(new URL('./factsClient.js', import.meta.url), 'utf8')
  const keys = new Set([...window.matchAll(/'(ws\.(?:facts|biz)\.[A-Za-z_.]+)'/g)].map((m) => m[1]))
  for (const v of ['business', 'mine', 'shared', 'waiting']) { keys.add(`ws.facts.view.${v}`); keys.add(`ws.facts.empty.${v}`) }
  keys.add('ws.facts.count_one'); keys.add('ws.facts.count_other')
  const has = (d, k) => k in d || (`${k}_one` in d && `${k}_other` in d)
  // an English-only key waiting for the language system (englishOnly.js) shows its English sentence
  const waiting = new Set(WAITING_FOR_THE_LANGUAGE_SYSTEM)
  const missing = [...keys].filter((k) => !k.endsWith('.') && (!has(en, k) || (!has(he, k) && !waiting.has(k))))
  assert.deepEqual(missing, [])
})
