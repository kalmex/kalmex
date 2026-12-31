// What the command deck keeps when a reading fails: the last answer with the time it was right, and nothing where nothing was
// ever read. No browser, no server.
import { test, mock } from 'node:test'
import assert from 'node:assert/strict'
import { createDeckStore, KEYS } from './deckStore.js'

const EMPTY_DAY = { numbers: KEYS.map(key => ({ key, state: 'ok', count: 0 })), day: [] }
const NOW = Date.parse('2026-12-30T11:02:00Z')

function deck(t) {
  mock.timers.enable({ apis: ['Date', 'setTimeout'], now: NOW })
  t.after(() => mock.timers.reset())
  const server = { fails: false, today: EMPTY_DAY, mails: { state: 'ok', rows: [] } }
  const store = createDeckStore({ json: async path => {
    if (server.fails === true || server.fails === path) throw Object.assign(new Error('unavailable'), { status: 503 })
    return structuredClone(path === '/deck/today' ? server.today : server.mails)
  } })
  t.after(store.subscribe(() => {}))
  const settle = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve() }
  return { server, store, settle, read: async () => { store.read(); await settle() }, pass: async ms => { mock.timers.tick(ms); await settle() } }
}

test('a day that was read and could not be read again keeps its numbers and says from when they are, until a reading works', async t => {
  const { server, store, read, pass } = deck(t)
  await read()
  assert.equal(store.get().asOf, null)
  server.fails = true
  await pass(10 * 60 * 1000)
  assert.equal(store.get().asOf, NOW, 'the time of the reading that worked')
  assert.deepEqual(store.get().today, EMPTY_DAY)
  await read()
  assert.equal(store.get().asOf, NOW, 'a second failure does not make them younger')
  server.fails = false
  await pass(60 * 1000)
  assert.equal(store.get().asOf, null, 'and a reading that works takes the mark away')
})

test('without any earlier reading there is no number and no time', async t => {
  const { server, store, read } = deck(t)
  server.fails = true
  await read()
  assert.deepEqual(store.get().today.numbers.map(n => n.state), KEYS.map(() => 'unknown'))
  assert.equal(store.get().asOf, null)
})

test('a number asked for again while the server is away does not stay "reading"', async t => {
  const { server, store, read, settle } = deck(t)
  server.today = { ...EMPTY_DAY, numbers: EMPTY_DAY.numbers.map(n => (n.key === 'mails' ? { key: n.key, state: 'unknown' } : n)) }
  await read()
  server.fails = true
  store.again()
  await settle()
  assert.equal(store.get().today.numbers.find(n => n.key === 'mails').state, 'unknown')
  assert.equal(store.get().asOf, NOW)
})

test('the open list of mails has its own time, and it goes with the list', async t => {
  const { server, store, read, pass, settle } = deck(t)
  await read()
  const close = store.openMails()
  await settle()
  await pass(60 * 1000)
  const readAt = Date.now()
  server.fails = '/deck/mails'
  await pass(60 * 1000)
  assert.equal(store.get().asOf, readAt)
  assert.equal(store.get().mails.state, 'ok')
  close()
  assert.equal(store.get().asOf, null)
})
