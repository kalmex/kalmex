// The chosen model can not be used and another one answers: the button names both, the model that answers can be made the
// person's own with one press.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { buttonWords, insteadOf, orbModelWords, quickSections } from '../../shell/workspace/modelChoice.js'

const EN = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
const FIX = JSON.parse(readFileSync(new URL('../../../test-fixtures/model-views.json', import.meta.url), 'utf8'))
const t = (k, o = {}) => String(EN[k] ?? k).replace(/{{(\w+)}}/g, (_, n) => (o[n] ?? ''))
const SONNET = 'claude-sonnet-5-5', SOL = 'gpt-6.2-sol'

test('the button names the chosen model and the one that answers; no model in the list looks chosen', () => {
  const instead = insteadOf(FIX.refused)
  assert.deepEqual(instead, { chosen: SONNET, business: false, why: 'no_credit', model: SOL, level: 'person', can: true })
  const words = buttonWords(t, FIX.refused)
  assert.equal(words.text, 'Claude Sonnet 5.5')
  assert.equal(words.instead, 'GPT 6.2 Sol answers now')
  assert.match(words.aria, /Claude Sonnet 5\.5.*GPT 6\.2 Sol answers now/)
  assert.equal(quickSections(FIX.refused)[0].skipped, true)
  assert.equal(orbModelWords(t, FIX.refused, { state: 'works' }), 'GPT 6.2 Sol', 'the orb names the model that answers')
  assert.equal(insteadOf(FIX.owner), null)
  assert.equal(buttonWords(t, FIX.owner).instead, undefined)
})

test('a chat with its own pick changes that pick; a model this person may not save is not offered', () => {
  const view = structuredClone(FIX.refused)
  const kind = view.kinds.find(k => k.kind === 'conversation')
  kind.values.chat = SONNET
  kind.resolved.dropped.unshift({ layer: 'chat', model: SONNET, reason: 'no_credit' })
  assert.equal(insteadOf(view).level, 'chat')
  kind.rows[SOL].refused.chat = 'not_allowed'
  assert.equal(insteadOf(view).can, false)
})

test('the button names the person\'s own model when it is the one that answers, never "No model" beside its answer', () => {
  const none = { kinds: [{ kind: 'conversation', resolved: null }], models: [] }
  assert.equal(buttonWords(t, none, { local: { mode: 'full', model: 'qwen3.5:9b' } }).text, 'qwen3.5:9b')
  assert.equal(buttonWords(t, none, { local: { mode: 'talk_only', model: 'qwen3.5:9b' } }).text, buttonWords(t, none).text, 'one that is off answers nothing')
  assert.notEqual(buttonWords(t, FIX.owner, { local: { mode: 'talk_only', model: 'qwen3.5:9b' } }).text, 'qwen3.5:9b', 'a cloud model answers there')
  assert.equal(buttonWords(t, none, null).text, buttonWords(t, none).text)
})
