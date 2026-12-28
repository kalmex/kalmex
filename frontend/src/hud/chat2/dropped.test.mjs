// S10 - MODEL-SELECTOR-M2-FIX: a pick that was not used is said under the reply. The conversation records every
// choice it skipped (`routing.dropped`: the layer, the model, why); the one chat screen says each under the reply in
// plain words (models.line.dropped with the reason's own line and the model that answered), read from the recorded
// routing only. Each reason has its test; a screen that stops drawing the line turns them red.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { applyEvent, droppedOf, failureKeyOf, initialState, workDefaultFallbackOf } from './requestState.js'
import { screenSource } from './screenSource.mjs'
import { ev } from './eventFakes.mjs'

const EN = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
const fill = (key, values = {}) => EN[key].replace(/\{\{(\w+)\}\}/g, (_, name) => values[name])
const modelName = (id) => String(id).replace(/(\d)-(\d)/g, '$1.$2').split('-')
  .map((word) => (word === 'gpt' ? 'GPT' : word.charAt(0).toUpperCase() + word.slice(1))).join(' ')

/** A reply as the stream gives it: received, the outcome with its routing, the answer. */
function reply(routing) {
  let s = initialState()
  for (const e of [
    ev(1, 'request.received', 'q1', { message: 'Hi', origin: 'person', request_seq: 1 }),
    ev(2, 'request.outcome', 'q1', { outcome: 'answer', basis: 'social', routing }),
    ev(3, 'answer.committed', 'q1', { kind: 'answer', text: 'Hello.', outputs: [] }),
    ev(4, 'request.state', 'q1', { state: 'answered' }),
  ]) s = applyEvent(s, e)
  return s.requests.q1
}

/** The words under the reply, as the screen writes them (DroppedLines: the key, the reason's line, the model names). */
const said = (req) => droppedOf(req).map(x => fill(x.business ? 'models.line.droppedBusiness' : 'models.line.dropped',
  { chosen: modelName(x.model), why: EN[`models.dropped.${x.why}`], model: modelName(x.answered) }))

const routing = (dropped) => ({ conversation: 'claude-sonnet-5-5@low', reason: 'conversation_fixed', fallback_from: null,
  retries: 0, tainted: false, outside: false, dropped })

for (const [reason, layer, model, words] of [
  ['not_allowed', 'chat', 'claude-haiku-5-5', 'Your choice Claude Haiku 5.5 cannot be used now (not allowed by your ' +
    'business). Answered with Claude Sonnet 5.5.'],
  ['no_key', 'person', 'gemini-4-argon', 'Your choice Gemini 4 Argon cannot be used now (no key for its provider in ' +
    'this business). Answered with Claude Sonnet 5.5.'],
  ['not_answering', 'chat', 'claude-fable-5-1', 'Your choice Claude Fable 5.1 cannot be used now (Kalmex cannot ' +
    'answer chats on it yet). Answered with Claude Sonnet 5.5.'],
]) {
  test(`a pick skipped as ${reason} is said under the reply with its reason and the model that answered`, () => {
    const req = reply(routing([{ layer, model, reason }]))
    assert.deepEqual(said(req), [words])
    assert.equal(droppedOf(req).length, 1, 'one line, and the reply foot is drawn for it (hasDot reads droppedOf)')
  })
}

test("the business's own default skipped is said as the business's choice; Kalmex's own skip is nobody's", () => {
  const req = reply(routing([{ layer: 'business', model: 'claude-opus-4-6', reason: 'retired' },
    { layer: 'kalmex', model: 'claude-sonnet-5-5', reason: 'not_ready' }]))
  assert.deepEqual(said(req), ["Your business's choice Claude Opus 4.6 cannot be used now (its provider retired it). " +
    'Answered with Claude Sonnet 5.5.'])
})

test('a reason with no line of its own reads the plain general one; nothing skipped says nothing', () => {
  assert.deepEqual(said(reply(routing([{ layer: 'chat', model: 'claude-haiku-5-5', reason: 'something_new' }]))),
    ['Your choice Claude Haiku 5.5 cannot be used now (it cannot run right now). Answered with Claude Sonnet 5.5.'])
  assert.deepEqual(droppedOf(reply(routing(undefined))), [])
  assert.deepEqual(droppedOf(reply(routing([]))), [])
})

test('every reason line of the pack is a reason the reader can give, and each has its words', () => {
  const reasons = Object.keys(EN).filter(k => k.startsWith('models.dropped.')).map(k => k.split('.').pop())
  for (const r of ['not_allowed', 'no_key', 'not_answering', 'retired', 'cannot_do', 'other']) assert.ok(reasons.includes(r), r)
})

test('the one chat screen draws the line under the reply, from the recorded routing', () => {
  const dot = screenSource('rows/ReplyDot.jsx')
  const row = screenSource('rows/RequestRow.jsx')
  assert.match(dot, /export function DroppedLines\(\{ req, state,[\s\S]*newModelNote\(state, req\)[\s\S]*data-testid="chat2-dropped"/)
  assert.match(row, /<DroppedLines req=\{req\} state=\{state\}/, 'the reply foot draws the skipped choices')
  assert.match(dot, /droppedOf\(req\)\.length/, 'a reply with a skipped choice has its foot')
})


test('the delegate shows the recorded jobs fallback and its model', () => {
  const work = { model: 'claude-opus-5-5', layer: 'kalmex',
    dropped: [{ layer: 'business', model: 'gemini-4-argon', reason: 'no_key' }] }
  const req = { outcome: 'delegate', ack: 'I will think about it.', routing: { work } }
  assert.deepEqual(workDefaultFallbackOf(req), { chosen: 'gemini-4-argon', model: 'claude-opus-5-5' })
  assert.equal(workDefaultFallbackOf({ ...req, ack: null }), null)
  assert.equal(workDefaultFallbackOf({ ...req, outcome: 'answer' }), null)
  assert.deepEqual(workDefaultFallbackOf({ ...req, routing: { work: { ...work, layer: 'allowance',
    model: 'claude-haiku-5-5', dropped: [{ layer: 'kalmex', model: 'claude-opus-5-5', reason: 'not_allowed' }] } } }),
  { model: 'claude-haiku-5-5' })
  assert.equal(workDefaultFallbackOf({ ...req, routing: { work: { ...work, layer: 'person' } } }), null)
  assert.equal(failureKeyOf({ origin: 'form', failure: { code: 'model_not_allowed' } }), 'refusal.model.notAllowed')
})

test('a move from a local model to the cloud is the handover line', async () => {
  const { handoverOf } = await import('./requestState.js')
  const moved = reply({ ...routing([]), reason: 'fallback', fallback_from: 'local:qwen3.5:2b@None' })
  assert.deepEqual(handoverOf(moved), { from: 'local:qwen3.5:2b', answered: 'claude-sonnet-5-5' })
  assert.match(EN['hud.chat2.failure.local_not_answering'], /did not answer/)
})
