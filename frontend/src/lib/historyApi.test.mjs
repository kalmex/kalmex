// The chat history API talks only through the shell's backend client: the client adds the
// person's token and the open business; the API never reaches the older lib/api.js or the old /chats routes.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createHistoryApi } from './historyApi.js'

const HERE = dirname(fileURLToPath(import.meta.url))

function fakeBackend() {
  const calls = []
  return {
    calls,
    json: async (path, init) => { calls.push({ kind: 'json', path, init }); return { ok: true } },
    request: async (path, init) => {
      calls.push({ kind: 'request', path, init })
      const body = 'data: {"type":"text","text":"Hello"}\n\ndata: {"type":"done","result":{"reply":"Hello"}}\n\n'
      return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
    },
  }
}

test('every call goes to /history through the shell backend client', async () => {
  const backend = fakeBackend()
  const api = createHistoryApi(backend)
  await api.listThreads({ scope: 'mine' })
  await api.resume()
  await api.outcome('t1')
  await api.messagesPage('t1', 'cursor')
  await api.threadResults('t1')
  await api.shareThread('t1', true)
  await api.listResults()
  await api.openResult('r1')
  await api.shareResult('r1', false)
  assert.deepEqual(backend.calls.map((c) => c.path), [
    '/history/threads?scope=mine&offset=0&limit=20', '/history/resume', '/history/threads/t1',
    '/history/threads/t1/messages?before=cursor&limit=25', '/history/threads/t1/results', '/history/threads/t1/share',
    '/history/results?scope=all&offset=0&limit=20', '/history/results/r1', '/history/results/r1/share',
  ])
  assert.equal(JSON.parse(backend.calls[5].init.body).shared, true)
  // the client itself names the person and the business: the API never sets either
  for (const c of backend.calls) assert.ok(!JSON.stringify(c.init || {}).match(/Authorization|X-Kalmex-Workspace/i))
})

test('History reaches no old conversation route: no retry (B1, it is retried in the chat on the runtime)', () => {
  const api = createHistoryApi(fakeBackend())
  assert.equal(api.retryMessage, undefined)
  for (const file of ['historyApi.js', join('..', 'components', 'history', 'HistoryScreen.jsx')]) {
    assert.doesNotMatch(readFileSync(join(HERE, file), 'utf8'), /\/retry\b|retryMessage/, file)
  }
})

test('without the shell backend client there is no history API', () => {
  assert.throws(() => createHistoryApi(null), /shell backend client/)
})

test('the history screen and its API depend on neither the older lib/api.js nor the old /chats routes', () => {
  for (const file of ['historyApi.js', join('..', 'components', 'history', 'HistoryScreen.jsx'), join('..', 'shell', 'screens', 'History.jsx')]) {
    const text = readFileSync(join(HERE, file), 'utf8')
    assert.ok(!/from ['"][./]*(lib\/)?api['"]|lib\/api['"]/.test(text), `${file} imports lib/api.js`)
    assert.ok(!/['"`]\/chats\b/.test(text), `${file} calls the old /chats routes`)
  }
})
