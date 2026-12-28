import test from 'node:test'
import assert from 'node:assert/strict'
import { readJson, canRetryRead } from './readJson.js'
import { createHistoryApi } from '../../lib/historyApi.js'
import { createChatsClient } from '../../hud/chat2/chatsClient.js'

const tick = async (t, ms) => {
  t.mock.timers.tick(ms)
  await new Promise(resolve => setImmediate(resolve))
}

test('one transient failure recovers on the second GET after one second', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  for (const error of [{ status: 500 }, { status: 520 }, { status: 502 }, { status: 503 }, { status: 504 }, { code: 'try_again' },
    new DOMException('late', 'TimeoutError'), new TypeError('offline'), null]) {
    let calls = 0
    const read = readJson({ async json() {
      if (++calls === 1) {
        if (!error) return null
        throw error
      }
      return 'ok'
    } }, '/read')
    await tick(t, 0)
    await tick(t, 999)
    assert.equal(calls, 1)
    await tick(t, 1)
    assert.equal(await read, 'ok')
    assert.equal(calls, 2)
  }
})

test('two attempts at 0 and 1 second, then return the failure', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let calls = 0
  const error = { status: 503 }
  const result = readJson({ async json() { calls++; throw error } }, '/read').catch(e => e)
  await tick(t, 0)
  await tick(t, 1000)
  assert.equal(await result, error)
  assert.equal(calls, 2)
})

test('403, 404 and other refusals stop after one request', async () => {
  for (const error of [{ status: 401 }, { status: 403 }, { status: 404 }, { status: 410 }, { status: 422 },
    { status: 403, code: 'try_again' }, { code: 'history_gone' }, { code: 'history_access_refused' }]) {
    let calls = 0
    await assert.rejects(readJson({ async json() { calls++; throw error } }, '/read'), e => e === error)
    assert.equal(calls, 1)
    assert.equal(canRetryRead(error), false)
  }
})

test('leaving during or after the wait stops history, chat list and opening reads', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let calls = 0
  const backend = { async json() { calls++; throw { status: 503 } }, request() {} }
  const api = createHistoryApi(backend)
  const chats = createChatsClient({ backend })
  for (const read of [s => api.outcome('c', s), s => api.listThreads({}, s), s => api.messagesPage('c', 'older', 25, s),
    s => api.listResults({}, s), s => api.openResult('r', s), s => chats.threads({}, s), chats.resume, chats.trashedChats]) {
    for (const tries of [1, 2]) {
      calls = 0
      const controller = new AbortController()
      const result = read(controller.signal).catch(() => {})
      await tick(t, 0)
      if (tries === 2) await tick(t, 1000)
      controller.abort()
      await tick(t, 5000)
      assert.equal(calls, tries)
      await result
    }
  }
})

test('share and chat creation are posted only once on 503', async () => {
  let calls = 0
  const backend = { async json(path, init) { calls++; assert.equal(init.method, 'POST'); throw { status: 503 } }, request() {} }
  const api = createHistoryApi(backend)
  await assert.rejects(api.shareResult('r', true), { status: 503 })
  await assert.rejects(api.shareThread('c', true), { status: 503 })
  await assert.rejects(createChatsClient({ backend }).create(), { status: 503 })
  assert.equal(calls, 3)
})
