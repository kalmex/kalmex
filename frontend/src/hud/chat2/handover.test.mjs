// S10 - MODEL-SELECTOR-M5 (design Part 8 and 3.5): when the chosen model's provider pauses, the reply is answered by the
// handover model and says so under it ("Answered by X: Y could not answer just now."), read from the recorded routing only
// (reason fallback, fallback_from, conversation). A model skipped as paused is said once, by that line, never also as a
// dropped pick. When a model was retired, the model screens say each move of the mover once, with what runs instead
// (GET /models `moved`, frontend/test-fixtures/model-views.json, built by the backend). A screen that stops drawing a
// line turns these red.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { applyEvent, canStopAnswer, droppedOf, handoverOf, initialState } from './requestState.js'
import { screenSource } from './screenSource.mjs'
import { ev } from './eventFakes.mjs'
import { movedLines } from '../../shell/workspace/modelChoice.js'

const EN = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
const CHAT = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'))
const FIX = JSON.parse(readFileSync(new URL('../../../test-fixtures/model-views.json', import.meta.url), 'utf8'))
const t = (k, o = {}) => String(EN[k] ?? k).replace(/{{(\w+)}}/g, (_, n) => (o[n] ?? ''))
const fill = (key, values = {}) => EN[key].replace(/\{\{(\w+)\}\}/g, (_, name) => values[name])
const modelName = (id) => String(id).replace(/(\d)-(\d)/g, '$1.$2').split('-')
  .map((word) => (word === 'gpt' ? 'GPT' : word.charAt(0).toUpperCase() + word.slice(1))).join(' ')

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

const said = (req) => {
  const h = handoverOf(req)
  return h ? fill('models.line.handover', { model: modelName(h.answered), chosen: modelName(h.from) }) : null
}

test('a reply handed over names the model that answered and the one that was not answering', () => {
  const req = reply({ conversation: 'claude-haiku-5-5@low', reason: 'fallback', fallback_from: 'claude-sonnet-5-5@low',
    retries: 0, tainted: false, outside: false, chosen: 'chosen_by_person',
    dropped: [{ layer: 'chat', model: 'claude-sonnet-5-5', reason: 'paused' }] })
  assert.equal(said(req), 'Answered by Claude Haiku 5.5: Claude Sonnet 5.5 could not answer just now.')
  assert.deepEqual(droppedOf(req), [], 'the paused pick is said once, by the handover line')
  assert.equal(CHAT['hud.chat2.why.fallback'], 'Answered by another model: the chosen one could not answer just now.')
})

test('a reply not handed over says nothing of a handover', () => {
  assert.equal(handoverOf(reply({ conversation: 'claude-sonnet-5-5@low', reason: 'conversation_fixed',
    fallback_from: null, retries: 0, tainted: false, outside: false })), null)
  assert.equal(handoverOf(reply({ conversation: 'claude-sonnet-5-5@low', reason: 'fallback',
    fallback_from: 'claude-sonnet-5-5@low', retries: 0, tainted: false, outside: false })), null, 'the same model')
})

test('the one chat screen draws the handover line under the reply, from the recorded routing', () => {
  const dot = screenSource('rows/ReplyDot.jsx')
  assert.match(dot, /newModelNote\(state, req\)[\s\S]*data-testid="chat2-handover"[\s\S]*models\.line\.handover/)
  assert.match(dot, /export const hasDot = [\s\S]*handoverOf\(req\)/, 'a reply handed over has its foot')
})

test("the mover's notices are said once each, with the model that runs instead", () => {
  const lines = movedLines(t, FIX.moved)
  assert.deepEqual(lines.map((x) => [x.level, x.text]), [
    ['chat', 'Claude Sonnet 4.6 was retired by Anthropic. For replies, you now get Claude Sonnet 5.5.'],
    ['person', 'Claude Opus 4.6 was retired by Anthropic. For replies, you now get Claude Sonnet 5.5.'],
    ['business', 'Claude Opus 4.6 was retired by Anthropic. For background jobs, your business now gets Claude Sonnet 5.5.'],
  ])
  assert.ok(lines.every((x) => x.id), 'each has its notice to close')
  const none = movedLines(t, { ...FIX.moved, moved: [{ ...FIX.moved.moved[0], now: null }] })
  assert.match(none[0].text, /No other model is ready for replies yet\. Add a key for an AI provider in AI models\.$/)
})

test("the quick select shows this chat's notice and the person's own, never another chat's", () => {
  const other = { ...FIX.moved, moved: FIX.moved.moved.map((m) => (m.level === 'chat' ? { ...m, here: false } : m)) }
  assert.deepEqual(movedLines(t, other, { here: true }).map((x) => x.level), ['person', 'business'])
  assert.deepEqual(movedLines(t, FIX.moved, { here: true }).map((x) => x.level), ['chat', 'person', 'business'])
})

test('both model screens draw the notices and close one through the one route', () => {
  const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8')
  const notes = read('../../shell/workspace/MovedNotes.jsx')
  assert.match(notes, /movedLines\(t, view, \{ here \}\)[\s\S]*data-testid="models-moved"[\s\S]*onSeen\(m\.id\)/)
  assert.match(read('./QuickSelect.jsx'), /<MovedNotes view=\{view\} here [\s\S]*client\.closeMoved\(id\)/)
  assert.match(read('../../shell/workspace/ModelsWindow.jsx'), /<MovedNotes view=\{setting\}[\s\S]*onSeen=\{seen\}/)
  assert.match(read('../../shell/workspace/modelsClient.js'), /closeMoved: \(id\) => call\(`\/models\/moves\/\$\{encodeURIComponent\(id\)\}\/seen`, \{ method: 'POST' \}\)/)
})

test('an answer can be stopped by its author before any words arrive', () => {
  const pending = applyEvent(initialState(), ev(1, 'request.received', 'q1', { message: 'Hello' }))
  assert.equal(canStopAnswer(pending, 'q1', { me: 'p1' }), true)
  assert.equal(canStopAnswer(pending, 'q1', { me: 'p2' }), false)
  const failed = applyEvent(pending, ev(2, 'request.state', 'q1', {
    state: 'failed', failure: { code: 'not_answering', plain_key: 'not_answering' },
  }))
  assert.equal(canStopAnswer(failed, 'q1', { me: 'p1' }), false)
})

test('a saved same-model timeout retry keeps its one explanation after replay', () => {
  const req = reply({ conversation: 'claude-sonnet-5-5@low', reason: 'conversation_fixed', fallback_from: null,
    retries: 1, first_token_retried: true })
  assert.equal(req.routing.first_token_retried, true)
  assert.equal(handoverOf(req), null)
  assert.match(screenSource('rows/ReplyDot.jsx'), /first_token_retried[\s\S]*data-testid="chat2-first-token-retry"/)
  assert.equal(fill('models.line.retryAfterTimeout'), 'I retried after the model timed out.')
})
