// The shell's backend client and business client (build S06's rules): what every request and socket
// carries, what a 401 and a 403 do, and how the open business is chosen, made, opened and kept.
// The modules are bundled with esbuild first (S06's shared modules import without file endings).
import nodeTest from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import { fileURLToPath } from 'node:url'
import { join, dirname } from 'node:path'

const HERE = dirname(fileURLToPath(import.meta.url))
const out = await build({
  stdin: { resolveDir: HERE, loader: 'js', contents: `
    export * from './backendClient.js'
    export * from '../workspace/workspaceClient.js'
    export * from '../workspace/standing.js'
    export * as store from '../../lib/workspace.js'
    export * from '../auth/emailLinks.js'
  ` },
  bundle: true, write: false, format: 'esm', platform: 'neutral', logLevel: 'error'
})
const m = await import('data:text/javascript;base64,' + Buffer.from(out.outputFiles[0].text).toString('base64'))

function memoryStorage() {
  const map = new Map()
  return { getItem: (k) => (map.has(k) ? map.get(k) : null), setItem: (k, v) => map.set(k, String(v)), removeItem: (k) => map.delete(k) }
}
function test(name, run) {
  return nodeTest(name, (t) => {
    for (const key of ['localStorage', 'sessionStorage']) {
      const previous = Object.getOwnPropertyDescriptor(globalThis, key)
      Object.defineProperty(globalThis, key, { value: memoryStorage(), configurable: true, writable: true })
      t.after(() => {
        if (previous) Object.defineProperty(globalThis, key, previous)
        else delete globalThis[key]
      })
    }
    return run(t)
  })
}

const BASE = 'https://api.kalmex.test'
const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })


function fakeAuth({ token = 't1', fresh = 't2' } = {}) {
  const listeners = new Set()
  return {
    token, refreshed: 0,
    async accessToken() { return this.token },
    async refresh() { this.refreshed++; this.token = fresh; return fresh },
    onChange(fn) { listeners.add(fn); return () => listeners.delete(fn) },
    emit(session, event) { for (const fn of listeners) fn(session, event) }
  }
}

test('a picture write cannot switch business while a token is obtained or refreshed', async () => {
  for (const stage of ['accessToken', 'refresh']) {
    let workspace = 'first'
    const sent = []
    const auth = fakeAuth()
    auth[stage] = async () => { workspace = 'second'; return 'fresh' }
    const client = m.createBackend({ base: BASE, auth, workspaceId: () => workspace,
      fetch: async (_, init) => { sent.push(init.headers['X-Kalmex-Workspace']); return json(401, {}) } })
    await assert.rejects(client.json('/profile/picture', { method: 'PUT', expectedScope: client.readScope() }),
      { name: 'AbortError' })
    assert.deepEqual(sent, stage === 'refresh' ? ['first'] : [])
  }
})

test('every backend request carries the token and the open business; other addresses carry neither', async () => {
  m.store.resetWorkspaceStore()
  m.store.setWorkspacePerson('p1')
  m.store.setWorkspace({ id: 'ws-a', name: 'A', role: 'owner' })
  const seen = []
  const backend = m.createBackend({ auth: fakeAuth(), base: BASE, fetch: async (url, init) => { seen.push({ url, headers: init.headers || {} }); return json(200, {}) } })
  await backend.request('/workspace/settings')
  await backend.request('/account/me', { workspace: false })
  await backend.request('https://elsewhere.example/x')
  await backend.request('/brain/models?token=leak&x=1')
  assert.equal(seen[0].headers.Authorization, 'Bearer t1')
  assert.equal(seen[0].headers['X-Kalmex-Workspace'], 'ws-a')
  assert.equal(seen[1].headers.Authorization, 'Bearer t1')
  assert.equal(seen[1].headers['X-Kalmex-Workspace'], undefined, 'account calls leave the business off')
  assert.deepEqual(seen[2].headers, {}, 'no token or business to another address')
  assert.equal(seen[3].url, `${BASE}/brain/models?x=1`, 'a credential never rides in a backend address')
})

test('a 401 refreshes the session once and tries again; a 403 only says that something was refused', async () => {
  m.store.resetWorkspaceStore()
  m.store.setWorkspacePerson('p1')
  m.store.setWorkspace({ id: 'ws-a', name: 'A', role: 'owner' })
  const auth = fakeAuth()
  const calls = []
  let answer = [json(401, { code: 'expired' }), json(200, { ok: true })]
  const backend = m.createBackend({ auth, base: BASE, fetch: async (url, init) => { calls.push(init.headers.Authorization); return answer.shift() } })
  assert.deepEqual(await backend.json('/account/me', { workspace: false }), { ok: true })
  assert.deepEqual(calls, ['Bearer t1', 'Bearer t2'])
  assert.equal(auth.refreshed, 1)
  const events = []
  backend.on((e) => events.push(e))
  answer = [json(403, { code: 'not_a_member', detail: 'You are not a member' })]
  await assert.rejects(backend.json('/workspaces/ws-a'), (e) => e.status === 403 && e.code === 'not_a_member' && /not a member/.test(e.message))
  assert.equal(m.store.getWorkspaceId(), 'ws-a', 'one request decides nothing about the business')
  assert.deepEqual(events, ['refused'])
})

test('after a refusal the server is asked once what the person may see, and only its answer changes the window', async () => {
  m.store.resetWorkspaceStore()
  m.store.setWorkspacePerson('p1')
  m.store.setWorkspace({ id: 'ws-a', name: 'A', role: 'admin' })
  const told = []
  let answer = () => ({ active: { id: 'ws-a', role: 'admin' }, workspaces: [{ id: 'ws-a', name: 'A', role: 'admin' }] })
  const asked = []
  const backend = { json: async (path, init) => { asked.push([path, init.headers['X-Kalmex-Workspace'], init.quiet]); return answer() } }
  const standing = () => m.createStanding({ backend, lost: (b) => told.push(['lost', b.id]), role: (b, role) => told.push(['role', b.id, role]),
    secondStep: () => told.push(['second step']) })
  const first = standing()
  await Promise.all([first.ask(), first.ask(), first.ask()])
  await new Promise((r) => setTimeout(r, 5))
  assert.deepEqual(asked, Array(2).fill(['/account/me', 'ws-a', true]), 'a burst of refusals: one question, and one more after it')
  assert.deepEqual(told, [], 'nothing changed: nothing happens')
  // no answer (a network cut, a server error, a sign-in that could not be checked) and a no about something else decide nothing
  for (const error of [new TypeError('network'), { status: 500 }, { status: 503 }, { status: 401 }, { status: 403, code: 'blocked' }]) {
    answer = () => { throw error }
    await first.ask()
  }
  assert.deepEqual(told, [])
  answer = () => ({ active: { id: 'ws-a', role: 'member' }, workspaces: [{ id: 'ws-a', name: 'A', role: 'member' }] })
  await first.ask()
  assert.deepEqual(told.splice(0), [['role', 'ws-a', 'member']])
  assert.equal(m.store.getWorkspace().role, 'member')
  answer = () => ({ two_step: { state: 'confirm' }, active: { id: 'ws-a', role: 'member' }, workspaces: [] })
  await first.ask()
  assert.deepEqual(told.splice(0), [['second step']])
  answer = () => { throw Object.assign(new Error(), { status: 403, code: 'not_a_member' }) }
  await first.ask()
  await first.ask()
  assert.deepEqual(told, [['lost', 'ws-a']], 'said once')
})

test('sockets carry the token and the business in the kalmex subprotocols, and refreshed tokens reach them', async () => {
  m.store.resetWorkspaceStore()
  m.store.setWorkspacePerson('p1')
  m.store.setWorkspace({ id: 'ws-b', name: 'B', role: 'member' })
  const opened = []
  class FakeSocket {
    constructor(url, protocols) { this.url = url; this.protocols = protocols; this.readyState = 1; this.sent = []; opened.push(this) }
    send(text) { this.sent.push(text) }
    addEventListener() {}
  }
  const auth = fakeAuth()
  const backend = m.createBackend({ auth, base: BASE, WebSocketImpl: FakeSocket })
  const socket = await backend.socket('/ws/chat?page=2')
  assert.equal(socket.url, 'wss://api.kalmex.test/ws/chat?page=2')
  assert.deepEqual(socket.protocols, ['kalmex.v1', 'kalmex.bearer.t1', 'kalmex.workspace.ws-b'])
  auth.emit({ access_token: 't9' }, 'TOKEN_REFRESHED')
  assert.deepEqual(socket.sent.map((s) => JSON.parse(s)), [{ type: 'kalmex.auth', token: 't9' }])
  await assert.rejects(backend.socket('/ws/x?access_token=abc'), /credential/)
})

function accountBackend(state) {
  return {
    calls: [],
    async json(path, init = {}) {
      this.calls.push([init.method || 'GET', path, init.body ? JSON.parse(init.body) : null])
      if (state.down) throw Object.assign(new Error('Failed to fetch'), { status: 0 })
      if (state.unavailable) throw Object.assign(new Error('Sign-in could not be checked; try again'), { status: 503, code: 'auth_unavailable' })
      if (state.ended) throw Object.assign(new Error('Not signed in'), { status: 401 })
      if (path === '/account/me') return { active: state.active || null, workspaces: state.list }
      if (path === '/workspaces' && init.method === 'POST' && JSON.parse(init.body).first && state.firstUsed) throw Object.assign(new Error('already made'), { status: 409, code: 'first_business_used' })
      if (path === '/workspaces' && init.method === 'POST') { const made = { id: `ws-${state.list.length + 1}`, name: JSON.parse(init.body).name, role: 'owner' }; state.list.push(made); return made }
      if (path === '/workspaces/switch') { const w = state.list.find((x) => x.id === JSON.parse(init.body).workspace_id); return { active: w } }
      throw new Error(`unexpected ${path}`)
    }
  }
}
const USER = { id: 'p7', email: 'noa@example.com', created_at: '2026-10-24T08:00:00Z', user_metadata: { business_name: 'Noa Studio', country: 'IL', full_name: 'Noa' } }

test('first time in: the business named at sign-up is made once, owned, and opened', async () => {
  m.store.resetWorkspaceStore(); localStorage.clear?.()
  const state = { list: [] }
  const backend = accountBackend(state)
  const client = m.createWorkspaceClient({ backend })
  const [a, b] = await Promise.all([client.load(USER), client.load(USER)])    // a screen asking twice at once
  assert.equal(a.status, 'ready'); assert.equal(b.status, 'ready')
  assert.equal(state.list.length, 1, 'one business, not two')
  assert.deepEqual({ name: a.workspace.name, role: a.workspace.role, country: a.workspace.country, currency: a.workspace.currency }, { name: 'Noa Studio', role: 'owner', country: 'IL', currency: 'ILS' })
  assert.equal(m.store.getWorkspaceId(), 'ws-1')
  assert.equal(m.store.rememberedWorkspace('p7').id, 'ws-1', 'remembered for this person')
})

test('deleted to nothing: the sign-up name makes no business again, the person gets the create screen', async () => {
  m.store.resetWorkspaceStore()
  const state = { list: [], firstUsed: true }
  const backend = accountBackend(state)
  const r = await m.createWorkspaceClient({ backend }).load(USER)
  assert.equal(r.status, 'onboarding')
  assert.equal(state.list.length, 0, 'no business was made')
  assert.equal(m.store.getWorkspaceId(), null)
})

test('Google or Apple sign-up has no form: no business is made, the person gets the create screen', async () => {
  m.store.resetWorkspaceStore()
  const state = { list: [] }
  const backend = accountBackend(state)
  const r = await m.createWorkspaceClient({ backend }).load({ ...USER, id: 'p-social', user_metadata: {} })
  assert.equal(r.status, 'onboarding')
  assert.equal(backend.calls.filter(([method, path]) => method === 'POST' && path === '/workspaces').length, 0)
})

test('a member of another business with a sign-up name opens it and is never asked to create one', async () => {
  m.store.resetWorkspaceStore()
  const state = { list: [{ id: 'theirs', name: 'Their Place', role: 'member', last_used_at: '2026-10-20' }] }
  const backend = accountBackend(state)
  const r = await m.createWorkspaceClient({ backend }).load(USER)
  assert.equal(r.status, 'ready')
  assert.equal(r.workspace.id, 'theirs')
  assert.equal(backend.calls.filter(([method, path]) => method === 'POST' && path === '/workspaces').length, 0)
})

test('the remembered business wins while the person still belongs to it, then the most recent one', async () => {
  m.store.resetWorkspaceStore()
  const state = { list: [{ id: 'ws-1', name: 'One', role: 'owner', last_used_at: '2026-10-01' }, { id: 'ws-2', name: 'Two', role: 'member', last_used_at: '2026-10-20' }] }
  const client = m.createWorkspaceClient({ backend: accountBackend(state) })
  m.store.setWorkspacePerson('p7'); m.store.setWorkspace({ id: 'ws-1', name: 'One', role: 'owner' })
  assert.equal((await client.load(USER)).workspace.id, 'ws-1')
  state.list = state.list.filter((w) => w.id !== 'ws-1')                  // removed from it meanwhile
  assert.equal((await client.load(USER)).workspace.id, 'ws-2')
})

test('an answer without the list of businesses is asked again and the remembered business stays', async () => {
  m.store.resetWorkspaceStore()
  m.store.setWorkspacePerson('p7'); m.store.setWorkspace({ id: 'ws-1', name: 'One', role: 'owner' })
  for (const answer of [null, {}, { workspaces: null }]) {
    const client = m.createWorkspaceClient({ backend: { json: async () => answer } })
    assert.deepEqual(await client.load(USER), { status: 'retrying' })
    assert.equal(m.store.rememberedWorkspace('p7').id, 'ws-1')
  }
})

test('no business and none named: name one; backend out of reach: the remembered one, else say so; a 401 that stands is asked again', async () => {
  m.store.resetWorkspaceStore()
  const nobody = { ...USER, id: 'p8', user_metadata: {} }
  const state = { list: [] }
  const client = m.createWorkspaceClient({ backend: accountBackend(state) })
  assert.equal((await client.load(nobody)).status, 'onboarding')
  state.down = true
  assert.equal((await client.load(nobody)).status, 'error')
  m.store.setWorkspacePerson('p8'); m.store.setWorkspace({ id: 'ws-9', name: 'Nine', role: 'owner' })
  const offline = await client.load(nobody)
  assert.deepEqual([offline.status, offline.offline, offline.workspace.id], ['ready', true, 'ws-9'])
  // The database outage keeps the session open and asks the workspace gate to retry.
  state.down = false; state.unavailable = true
  assert.deepEqual(await client.load(nobody), { status: 'retrying' })
  assert.equal(m.store.rememberedWorkspace(nobody.id).id, 'ws-9')
  state.unavailable = false
  assert.equal((await client.load(nobody)).status, 'onboarding')
  state.ended = true
  assert.equal((await client.load(nobody)).status, 'retrying')
})

test('a confirmation link at the app root opens the confirmation screen', async () => {
  let replaced = ''
  const hist = { state: null, replaceState: (_s, _t, url) => { replaced = url } }
  m.captureEmailLinks({ pathname: '/', search: '?token_hash=abc&type=signup', hash: '' }, hist)
  assert.equal(replaced, '/confirm?token_hash=abc&type=signup')
})

test('opening another business switches on the backend, remembers it and reloads', async () => {
  m.store.resetWorkspaceStore()
  const state = { list: [{ id: 'ws-1', name: 'One', role: 'owner' }, { id: 'ws-2', name: 'Two', role: 'admin' }] }
  let reloaded = 0
  const client = m.createWorkspaceClient({ backend: accountBackend(state), reload: () => { reloaded++ } })
  await client.load(USER)
  await client.open({ id: 'ws-2', name: 'Two' })
  assert.equal(m.store.getWorkspaceId(), 'ws-2')
  assert.equal(m.store.rememberedWorkspace('p7').id, 'ws-2')
  assert.equal(reloaded, 1)
})

test('signing out (here or in another tab) closes the open sockets at once, not at the server\'s re-check', async () => {
  m.store.resetWorkspaceStore()
  m.store.setWorkspacePerson('p1')
  m.store.setWorkspace({ id: 'ws-c', name: 'C', role: 'owner' })
  class FakeSocket {
    constructor(url, protocols) { this.url = url; this.protocols = protocols; this.readyState = 1; this.closed = null; this.listeners = {} }
    send() {}
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn) }
    close(code, reason) { this.closed = { code, reason }; this.readyState = 3; for (const fn of this.listeners.close || []) fn() }
  }
  const auth = fakeAuth()
  const backend = m.createBackend({ auth, base: BASE, WebSocketImpl: FakeSocket })
  const a = await backend.socket('/ws/one')
  const b = await backend.socket('/ws/two')
  b.close(1000, 'done')                                  // one already closed by its screen
  auth.emit({ access_token: 't3' }, 'TOKEN_REFRESHED')   // a refresh keeps them open
  assert.equal(a.closed, null)
  auth.emit(null, 'SIGNED_OUT')
  assert.deepEqual(a.closed, { code: 4401, reason: 'signed out' })
  assert.deepEqual(b.closed, { code: 1000, reason: 'done' }, 'a closed socket is not closed again')
  const c = await backend.socket('/ws/three')              // a socket opened later is closed by the next sign-out
  auth.emit(null, 'SIGNED_OUT')
  assert.equal(c.closed.code, 4401)
})

test('action and plan decisions notify the live reader without sending row data', async () => {
  const backend = m.createBackend({ auth: fakeAuth(), base: BASE, workspaceId: () => 'a', fetch: async () => json(200, {}) })
  const events = []
  backend.on((...event) => events.push(event))
  for (const path of ['actions/card/decide', 'approvals/card/decide', 'work/work/plan/plan/decide', 'work/work/stop', 'work/work/info']) {
    await backend.request('/brain/v2/' + path, { method: 'POST' })
  }
  await backend.request('/background/actions')
  assert.deepEqual(events, Array.from({ length: 5 }, () => ['action-decision']))
})

test('window reads retry once, while approval, message, send and changes run once', async () => {
  const calls = new Map()
  const backend = m.createBackend({ base: BASE, fetch: async (url, init) => {
    const key = (init.method || 'GET') + url
    const count = (calls.get(key) || 0) + 1
    calls.set(key, count)
    return json(count === 1 ? 500 : 200, { ok: true })
  } })
  const reads = ['/account/me', '/workspace/settings', '/facts?view=all', '/facts/1', '/connections', '/background/jobs']
  const writes = ['/brain/v2/approvals/a/decide', '/brain/v2/chats/c/messages', '/connections/start', '/facts/1/correct']
  await Promise.all(reads.map(async path => assert.equal((await backend.request(path)).status, 200)))
  await Promise.all(writes.map(async path => assert.equal((await backend.request(path, { method: 'POST' })).status, 500)))
  for (const path of reads) assert.equal(calls.get('GET' + BASE + path), 2)
  for (const path of writes) assert.equal(calls.get('POST' + BASE + path), 1)
})

test('a late answer and a delayed retry cannot move between businesses', async () => {
  for (const status of [200, 503]) {
    let business = 'first', calls = 0
    const backend = m.createBackend({ base: BASE, workspaceId: () => business, fetch: async () => {
      calls++
      if (status === 200) business = 'second'
      else setTimeout(() => { business = 'second' }, 20)
      return json(status, { private: true })
    } })
    await assert.rejects(backend.request('/facts'), { name: 'AbortError' })
    assert.equal(calls, 1)
  }
})

test('signing out leaves which business this browser opens next, never its name', async () => {
  const { forgetBusinessNames } = await import('../../lib/workspace.js')
  const kept = new Map([['kalmex_workspace:p1', JSON.stringify({ id: 'b1', name: 'North Shop', role: 'owner' })], ['kalmex_workspace:p2', '{"id":""}'], ['other', 'North']])
  const store = { get length() { return kept.size }, key: (i) => [...kept.keys()][i] ?? null, getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v), removeItem: (k) => kept.delete(k) }
  forgetBusinessNames(store)
  assert.deepEqual([...kept], [['kalmex_workspace:p1', '{"id":"b1"}'], ['other', 'North']])
})
