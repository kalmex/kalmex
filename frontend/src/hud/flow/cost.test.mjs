// The cost under the steps of an answer (27 Dec 2026: a line of Kalmex itself said "cost not settled yet" for good).
import test from 'node:test'
import assert from 'node:assert/strict'
import { costOf } from './flow.js'

const t = key => key
const of = (kinds, cost_usd = null) => costOf(t, { cost_usd, steps: kinds.map(kind => ({ kind })) })

test('an answer no AI wrote costs nothing; one an AI wrote waits for its price', () => {
  assert.equal(of(['asked', 'given', 'own']), '$0.00')
  assert.equal(of(['asked', 'given', 'think', 'answer']), 'hud.flow.costOpen')
  assert.equal(of(['asked', 'given', 'think', 'own']), 'hud.flow.costOpen')
  assert.equal(of(['asked', 'given', 'think', 'answer'], 0.25), '$0.25')
})
