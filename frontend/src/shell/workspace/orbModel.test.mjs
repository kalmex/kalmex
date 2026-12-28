// S10.33 point 8h: the words under the orb name the model that answers a new chat, of any provider or this computer.
import test from 'node:test'
import assert from 'node:assert/strict'
import { orbModelWords } from './modelChoice.js'

const t = (k) => ({ 'hud.ai.chat.noAi': 'No AI yet', 'models.quick.none': 'No model', 'models.quick.loading': '...' }[k] || k)
const view = (model, label) => ({ models: [{ id: model, label }], kinds: [{ kind: 'conversation', resolved: { model }, honoured: true }] })

test('an OpenAI choice', () => assert.equal(orbModelWords(t, view('gpt-6.2-sol', 'GPT 6.2 Sol'), { state: 'works' }), 'GPT 6.2 Sol'))
test('a Google choice', () => assert.equal(orbModelWords(t, view('gemini-3.8-flash', 'Gemini 3.8 Flash'), { state: 'works' }), 'Gemini 3.8 Flash'))
test('a local choice that answers everything', () =>
  assert.equal(orbModelWords(t, view('claude-sonnet-5-5', 'Claude Sonnet 5.5'), { state: 'works', local: { mode: 'full', model: 'qwen3.5:9b' } }), 'qwen3.5:9b'))
test('a local guide only does not take the chat', () =>
  assert.equal(orbModelWords(t, view('gpt-6.2-sol', 'GPT 6.2 Sol'), { state: 'works', local: { mode: 'talk_only', model: 'qwen3.5:9b' } }), 'GPT 6.2 Sol'))
test('only a business without a key has no AI yet; one whose key is refused keeps its model', () => {
  const words = state => orbModelWords(t, view('gpt-6.2-sol', 'GPT 6.2 Sol'), { state })
  assert.deepEqual(['no_key', 'key_rejected', 'no_credit'].map(words), ['No AI yet', 'GPT 6.2 Sol', 'GPT 6.2 Sol'])
})
