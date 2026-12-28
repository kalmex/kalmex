// The one hook every listening screen uses (S123 - LIVE-L3, live channel design 4.1): useLive(kinds, reread) calls the
// screen's own read again when a note of its kinds comes, with nothing in its hand; the screen shows only what its read
// returned, never a value of the note. Rendered for real (react-test-renderer) on the real reader (liveChannel.js) over
// a fake backend and a fake clock (liveFakes.mjs).
//
// Run:  node src/live/useLive.test.mjs
import { test } from 'node:test'
import assert from 'node:assert/strict'
import React from 'react'
import { act, create } from 'react-test-renderer'
import { LiveProvider, useLive } from './useLive.js'
import { createLiveReader, SPACING_MS } from './liveChannel.js'
import { fakeBackend, fakeClock, fakePage } from './liveFakes.mjs'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const h = React.createElement
const PERSON = '00000000-0000-4000-8000-0000000000a1'
const NOTE_REF = '00000000-0000-4000-8000-00000000beef'

function reader(business, clock = fakeClock(), backend = fakeBackend()) {
  const page = fakePage()
  const env = { document: page.document, target: page.target, navigator: page.navigator, Channel: null,
    setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout, now: clock.now }
  return { live: createLiveReader({ backend, person: PERSON, business, env, cursorStore: new Map() }), backend, clock }
}

// a screen as screens are written: it shows what its read returns; whatever reaches `reread` it would show too
function Screen({ read, seen }) {
  const [shown, setShown] = React.useState('')
  const reread = React.useCallback(async (...given) => {
    seen.push(given)
    setShown(given.length ? JSON.stringify(given) : await read())
  }, [read, seen])
  React.useEffect(() => { void reread() }, []) // eslint-disable-line react-hooks/exhaustive-deps
  useLive(['chats.chats'], reread)
  return h('span', null, shown)
}

const move = (clock, ms) => act(async () => { await clock.advance(ms) })

test('a note makes the screen read again; it shows only what its own read returned, never the note', async () => {
  const { live, backend, clock } = reader('00000000-0000-4000-8000-0000000000b1')
  let n = 0
  const read = async () => `read ${(n += 1)}`
  const seen = []
  let tree
  await act(async () => { tree = create(h(LiveProvider, { reader: live }, h(Screen, { read, seen }))) })
  await move(clock, 0)
  assert.equal(JSON.stringify(tree.toJSON().children), '["read 1"]')
  const line = backend.lines[backend.lines.length - 1]
  line.send({ type: 'ready', after: 1 })
  line.send({ type: 'note', seq: 2, kind: 'chats.chats', ref: NOTE_REF, chat: NOTE_REF })
  await move(clock, SPACING_MS + 50)
  const text = JSON.stringify(tree.toJSON().children)
  assert.equal(text, '["read 2"]', 'the screen shows its second read')
  assert.doesNotMatch(text, /beef|chats\.chats|"seq"/, 'no value of the note reaches the screen')
  assert.deepEqual(seen, [[], []], 'reread is called with nothing in its hand')
  await act(async () => { tree.unmount() })
  line.send({ type: 'note', seq: 3, kind: 'chats.chats', ref: NOTE_REF, chat: null })
  await move(clock, SPACING_MS * 3)
  assert.equal(seen.length, 2, 'an unmounted screen is not read again')
  live.stop()
})

test('a new business gives a new reader: the screen leaves the old one and listens on the new one only', async () => {
  const clock = fakeClock()
  const one = reader('00000000-0000-4000-8000-0000000000b1', clock)
  const two = reader('00000000-0000-4000-8000-0000000000b2', clock)
  const seen = []
  let tree
  const read = async () => 'x'
  await act(async () => { tree = create(h(LiveProvider, { reader: one.live }, h(Screen, { read, seen }))) })
  await move(clock, 0)
  one.live.stop()
  await act(async () => { tree.update(h(LiveProvider, { reader: two.live }, h(Screen, { read, seen }))) })
  await move(clock, 0)
  const before = seen.length
  two.backend.lines[0].send({ type: 'ready', after: 0 })
  two.backend.lines[0].send({ type: 'note', seq: 1, kind: 'chats.chats', ref: null, chat: null })
  await move(clock, SPACING_MS + 50)
  assert.equal(seen.length, before + 1, 'the new business\'s note reads once')
  assert.equal(one.backend.open().length, 0, 'the old line is closed')
  await act(async () => { tree.unmount() })
  two.live.stop()
})

test('outside a business (no reader) useLive does nothing and the screen still reads on mount', async () => {
  const seen = []
  let tree
  await act(async () => { tree = create(h(LiveProvider, { reader: null }, h(Screen, { read: async () => 'alone', seen }))) })
  assert.equal(JSON.stringify(tree.toJSON().children), '["alone"]')
  await act(async () => { tree.unmount() })
})
