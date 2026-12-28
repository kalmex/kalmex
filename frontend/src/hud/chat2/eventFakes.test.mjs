// The one contract-valid fake (eventFakes.mjs) must refuse what the screen would ignore: every builder throws on a near
// miss, so no test can pass on events the screen drops (B5-P4A fix round 2, check 2 N3). And the contract's JS reader
// refuses a schema that misuses its own language (a receiver_enum with no enum).
import test from 'node:test'
import assert from 'node:assert/strict'
import { LEGACY_ROUTING, drop, ev, received, routing, words, workWords } from './eventFakes.mjs'
import { languageProblems } from './frameContract.mjs'

const refused = (build, why) => assert.throws(build, /a fake outside the contract/, why)

test('ev builds what the screen accepts and refuses a near miss of every kind', () => {
  assert.equal(ev(1, 'request.outcome', 'q1', { outcome: 'answer', routing: { ...LEGACY_ROUTING } }).type, 'request.outcome')
  refused(() => ev(1, 'request.outcome', 'q1', { outcome: 'maybe' }), 'a value out of its enum')
  refused(() => ev(1, 'request.outcome', 'q1', { outcome: 'answer', routing: routing('made_up') }), 'a made-up reason')
  refused(() => ev(1, 'answer.committed', 'q1', { text: 'Hi' }), 'a required field missing (kind)')
  refused(() => ev(1, 'ack.committed', 'q1', { text: 'x'.repeat(4001) }), 'longer than the contract')
  refused(() => ev(1, 'nope.type', 'q1', {}), 'an unknown type')
  refused(() => ev(0, 'notice', null, { code: 'x' }), 'a seq below 1')
  refused(() => ev(1, 'notice', null, { code: 'x' }, ''), 'an empty time')
})

test('received refuses a near miss', () => {
  assert.equal(received(1, 'q1', 'Hi').data.origin, 'person')
  refused(() => received(1, 'q1', 'Hi', { origin: 'email' }), 'an origin out of its enum')
  refused(() => received(1, 'q1', 'Hi', { request_seq: 0 }), 'a request seq below 1')
})

test('words, workWords and drop refuse a near miss', () => {
  assert.equal(words('q1', 0, 'Hi').by, 'conversation')
  refused(() => words('q1', 0, 'Hi', { attempt: 4 }), 'attempt above 3')
  refused(() => words('q1', 0, 'Hi', { part: 'control' }), 'a part with no place')
  refused(() => words('q1', 0, ''), 'empty text')
  refused(() => words('q1', -1, 'Hi', { legacy: true }), 'a negative offset')
  assert.equal(workWords('q1', 0, 'Found').by, 'work')
  refused(() => workWords('q1', 0, ''), 'empty work text')
  assert.equal(drop('q1').drop, true)
  refused(() => drop('q1', { generation: 0 }), 'generation below 1')
  refused(() => drop('q1', { part: 'ask' }), 'a part with no place')
})

test('the JS reader refuses a receiver_enum on a field with no enum', () => {
  assert.notDeepEqual(languageProblems({ fields: { x: { type: 'string', receiver_enum: ['a'] } } }), [])
  assert.deepEqual(languageProblems({ fields: { x: { type: 'string', enum: ['b'], receiver_enum: ['a'] } } }), [])
})
