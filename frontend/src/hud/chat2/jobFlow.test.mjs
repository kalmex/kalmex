// The steps of a running job are read one at a time: what changes while a read is out is read once more after it, never beside it
// (26 Dec 2026: a report's screen asked the same address twice at once).
import test from 'node:test'
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { act, create } from 'react-test-renderer'
import { LiveProvider } from '../../live/useLive.js'
import { useJobFlow } from '../flow/useAnswerFlow.js'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const job = (state) => ({ job: { state }, steps: [] })

async function shown(said = 1) {
  const out = []
  const backend = { request: (path) => new Promise(done => out.push({ path, answer: (record) => done({ ok: true, status: 200, json: async () => record }) })) }
  let note, seen
  const reader = { subscribe: (_, reread) => { note = reread; return () => {} } }
  const Part = ({ said }) => { seen = useJobFlow({ backend, card: 'c1', said }); return null }
  const draw = (said) => createElement(LiveProvider, { reader }, createElement(Part, { said }))
  let ui
  await act(async () => { ui = create(draw(said)) })
  return { out, note: () => act(async () => note()), say: (n) => act(async () => ui.update(draw(n))), answer: (n, record) => act(async () => out[n].answer(record)),
    seen: () => seen, close: () => act(async () => ui.unmount()) }
}

test('three changes while a read is out are one more read, after it', async () => {
  const s = await shown()
  assert.equal(s.out.length, 1)
  await s.note(); await s.say(2); await s.note()
  assert.equal(s.out.length, 1, 'nothing is asked beside the read that is out')
  await s.answer(0, job('running'))
  assert.equal(s.out.length, 2, 'and once more after it')
  await s.answer(1, job('running'))
  assert.equal(s.out.length, 2)
  await s.note()
  assert.equal(s.out.length, 3, 'a later note is read at once')
  await s.close()
})

test('a job that ended is not read again by itself, only when the chat got a new answer', async () => {
  const s = await shown()
  await s.answer(0, job('done'))
  assert.equal(s.seen().record.job.state, 'done')
  await s.note()
  assert.equal(s.out.length, 1)
  await s.say(2)
  assert.equal(s.out.length, 2)
  await s.close()
})
