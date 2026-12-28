// The cards of one answer stand in the order they were asked for, in whatever order they were written and said.
import test from 'node:test'
import assert from 'node:assert/strict'
import { applyEvent, initialState } from './requestState.js'
import { ev, received } from './eventFakes.mjs'

const card = (seq, id, place, more = {}) => ev(seq, more.state && more.state !== 'waiting' ? 'action.changed' : 'action.opened', 'q1', {
  action_id: id, tool: 'create_task', title: 'Add a task', fields: [], outside: [], always: false, state: 'waiting', result: null, ...(place === null ? {} : { place }), ...more })
const order = events => events.reduce(applyEvent, initialState()).requests.q1.actions.map(a => a.action_id)

test('cards written side by side stand as they were asked for, also after one of them was decided', () => {
  const said = [received(1, 'q1', 'three tasks'), card(2, 'press', 2), card(3, 'vaskel', 0), card(4, 'ink', 1)]
  assert.deepEqual(order(said), ['vaskel', 'ink', 'press'])
  assert.deepEqual(order([...said, card(5, 'ink', 1, { state: 'done', result: { text: 'Added.' } })]), ['vaskel', 'ink', 'press'])
})

test('cards of an earlier version, without a place, stand as they came, after those with one', () => {
  assert.deepEqual(order([received(1, 'q1', 'x'), card(2, 'b', null), card(3, 'a', null)]), ['b', 'a'])
  assert.deepEqual(order([received(1, 'q1', 'x'), card(2, 'b', null), card(3, 'a', 0)]), ['a', 'b'])
})
