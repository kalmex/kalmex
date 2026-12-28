// The line under an answer about its model stands once, until it says something else.
import test from 'node:test'
import assert from 'node:assert/strict'
import { lastModelNote, newModelNote } from './requestState.js'

const SONNET = 'claude-sonnet-5-5', SOL = 'gpt-6.2-sol'
const answer = (seq, routing, authorId = 'p1') => ({ id: `r${seq}`, seq, authorId, answer: { text: 'Hello.' }, routing })
const chosen = (reason, model = SOL) => ({ conversation: `${model}@low`, reason: 'conversation_fixed', fallback_from: null,
  dropped: [{ layer: 'person', model: SONNET, reason }] })
const handed = (reason) => ({ ...chosen(reason), reason: 'fallback', fallback_from: SONNET })
const plain = { conversation: `${SONNET}@low`, reason: 'conversation_fixed', fallback_from: null }
const shown = (list) => {
  const state = { requests: Object.fromEntries(list.map(r => [r.id, r])) }
  return list.filter(r => { const { lines, handed: h } = newModelNote(state, r); return lines.length || h }).map(r => r.seq)
}

test('the line stands under the first answer it concerns, and again only when it changes', () => {
  // the first call that was refused, the answers after it and the next try a quarter of an hour later say one thing
  assert.deepEqual(shown([answer(1, handed('no_credit')), answer(2, chosen('no_credit')), answer(3, chosen('no_credit')),
    answer(4, handed('no_credit')), answer(5, chosen('no_credit'))]), [1])
  assert.deepEqual(shown([answer(1, chosen('no_credit')), answer(2, chosen('rejected')), answer(3, chosen('rejected'))]), [1, 2],
    'another reason')
  assert.deepEqual(shown([answer(1, chosen('no_credit')), answer(2, chosen('no_credit', 'gpt-6.1-sol'))]), [1, 2], 'another model')
  assert.deepEqual(shown([answer(1, chosen('no_credit')), answer(2, plain), answer(3, chosen('no_credit'))]), [1, 3],
    'the chosen model answered in between')
  assert.deepEqual(shown([answer(1, chosen('no_credit')), answer(2, chosen('no_credit'), 'p2')]), [1, 2], 'another person')
})

test('a refused account is said once: by its reason, not also as a model that could not answer just now', () => {
  const one = answer(1, handed('no_credit'))
  const note = newModelNote({ requests: { r1: one } }, one)
  assert.equal(note.lines.length, 1)
  assert.equal(note.handed, null)
  const paused = answer(1, handed('paused'))
  assert.deepEqual(newModelNote({ requests: { r1: paused } }, paused), { lines: [], handed: { from: SONNET, answered: SOL } })
})

test('the choice is read again after an answer another model gave, and not after an ordinary one', () => {
  const state = (...list) => ({ requests: Object.fromEntries(list.map(r => [r.id, r])) })
  assert.equal(lastModelNote(state(answer(1, plain)), 'p1'), '')
  assert.equal(lastModelNote(state(answer(1, plain), answer(2, chosen('no_credit'))), 'p1'), 'r2')
  assert.equal(lastModelNote(state(answer(1, chosen('no_credit')), answer(2, plain)), 'p1'), '')
  assert.equal(lastModelNote(state(answer(1, chosen('no_credit'))), 'p2'), '')
})
