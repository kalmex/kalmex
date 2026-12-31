// What the step "What Kalmex was given" shows: the names of customers that went along, as it shows the saved facts.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { partsOf, rowsOf } from './flow.js'

const en = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
const t = (key, { count, ...more } = {}) => {
  const text = en[count === undefined ? key : `${key}_${count === 1 ? 'one' : 'other'}`] ?? en[key] ?? key
  return Object.entries({ count, ...more }).reduce((s, [k, v]) => s.replaceAll(`{{${k}}}`, v), text)
}
const step = customers => ({ n: 2, kind: 'given', state: 'done', round: 0, ms: 5,
  given: { messages: 2, summary: false, now: '2026-12-30 10:00', business: [], files: [], tools: [], facts: [], ...(customers ? { customers } : {}) } })
const part = s => partsOf(t, s, [s], {}).find(p => p.key === 'customers')
const note = s => rowsOf(t, [s], {})[0].nodes[0].note

test('the names that went along stand there', () => {
  assert.deepEqual(part(step(['Juniper Lantern'])), { key: 'customers', title: 'Names of customers', lines: ['Juniper Lantern'] })
  assert.equal(note(step(['Juniper Lantern'])), '2 earlier messages, 0 saved facts, 1 customer name')
})
test('none went along: it says so', () => {
  assert.deepEqual(part(step([])).lines, ['None went along.'])
  assert.equal(note(step([])), '2 earlier messages, 0 saved facts')
})
test('an answer from before did not write them down: nothing is said about them', () => assert.equal(part(step(null)), undefined))
