import test from 'node:test'
import assert from 'node:assert/strict'
const kept = new Map()
globalThis.sessionStorage = { getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v), removeItem: (k) => kept.delete(k) }
const { pressedInChat, backToChat, againIn, leftConnections } = await import('./connectFromChat.js')

test('a Connect pressed in a chat comes back to that chat and repeats its request once', () => {
  pressedInChat('chat-1', 'request-1')
  assert.equal(backToChat(true), 'chat-1')
  assert.equal(againIn('chat-2'), null, 'never in another chat')
  assert.equal(againIn('chat-1'), 'request-1')
  assert.equal(againIn('chat-1'), null, 'once')
  assert.equal(backToChat(true), null, 'a later connection from Settings stays in Settings')
})

test('a connection that did not finish keeps the place for the next try and repeats nothing', () => {
  pressedInChat('chat-1', 'request-1')
  assert.equal(backToChat(false), null)
  assert.equal(againIn('chat-1'), null)
  assert.equal(backToChat(true), 'chat-1')
  assert.equal(againIn('chat-1'), 'request-1')
})

test('a press older than fifteen minutes is forgotten', () => {
  pressedInChat('chat-1', 'request-1')
  const now = Date.now
  Date.now = () => now() + 16 * 60 * 1000
  assert.equal(backToChat(true), null)
  Date.now = now
})

test('closing Connections clears the pending press before a later visit from settings', () => {
  pressedInChat('chat-1', 'request-1')
  leftConnections()
  assert.equal(backToChat(true), null)
  assert.equal(againIn('chat-1'), null)
})

test('a calendar connection reopens only the proposal for its task, never the task creation request', async () => {
  const { calendarIn } = await import('./connectFromChat.js')
  pressedInChat('chat', null, 'task')
  assert.equal(calendarIn('chat'), null)
  assert.equal(backToChat(true), 'chat')
  assert.equal(againIn('chat'), null)
  assert.equal(calendarIn('chat'), 'task')
  assert.equal(calendarIn('chat'), null)
})
