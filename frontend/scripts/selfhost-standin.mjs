// A self-hosted Kalmex in one process, for the browser tests of the AI key setup and the chat's lines without a working AI
// One origin like the Compose web service: the built app, /runtime-config.js (which makes the app a
// self-hosted one), /supabase/* (the local sign-in stand-in) and /api/* (the account and business routes of
// scripts/local-backend.mjs plus the routes below). Nothing real is called: a key is judged by its words (starts with
// "bad": rejected, "down": unreachable, "nocredit": accepted, then the first answer says no credit), a model server by the
// state a test sets. In memory; never part of the app.
//   node scripts/selfhost-standin.mjs --port 5201 --web http://localhost:5180 [--auth-port 54410]
// Test controls (the browser tests use them): POST /__dev/set {...state}, GET /__dev/state, GET /__dev/calls.
import http from 'node:http'
import crypto from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { readFileSync } from 'node:fs'
import { createAuthServer } from './local-auth.mjs'
import { ev, received, words as wordsFrame } from '../src/hud/chat2/eventFakes.mjs'

const KEYS = { anthropic: 'ANTHROPIC_API_KEY', openai: 'OPENAI_API_KEY', google: 'GOOGLE_API_KEY' }
const FIXTURE = JSON.parse(readFileSync(new URL('../test-fixtures/model-views.json', import.meta.url), 'utf8'))
const TESTED = { reached: false, measured: null, best: { model: 'qwen3.5:9b', name: 'Qwen 3.5 9B', low: 28, high: 30, of: 30, size_gb: 6.6, window: 32768, check_version: 4, date: '2026-12-15', hardware: 'RTX 3080 10 GB', ollama: '0.33.1' }, background: null, check_version: 4 }
const MODEL = { id: 'qwen3:8b', name: 'qwen3:8b', license: 'Apache-2.0', license_checked: true, offered: true, usable: true, size: '5 GB' }
const MODEL9 = { ...MODEL, id: 'qwen3.5:9b', name: 'qwen3.5:9b', size: '6.6 GB' }
const read = (req) => new Promise((resolve) => {
  let raw = ''
  req.on('data', (c) => { raw += c })
  req.on('end', () => { try { resolve(raw ? JSON.parse(raw) : {}) } catch { resolve(null) } })
})

export function createStandIn({ port = 5201, web = 'http://localhost:5180', authPort = 54410 } = {}) {
  const spaces = new Map()                                  // workspace id -> its AI state
  const defaults = { keys: [], health: {}, local: { server: 'none', saved: false, check: 'none', mode: 'none' } }
  const space = (id) => {
    if (!spaces.has(id)) spaces.set(id, { keys: new Set(defaults.keys), health: { ...defaults.health }, local: { ...defaults.local },
      calls: 0, chats: new Map(), added: [], tested: {}, unreachable: defaults.unreachable || false })
    return spaces.get(id)
  }
  const log = []
  let authServer = null
  const frameData = (frame) => 'data: ' + JSON.stringify(frame) + '\n\n'

  // the check of the person's model as the server says it (backend routers/ai_models.py _check_line): a simulated run
  // (30 cases, `checkMs` each), or a state a test sets (done, failed with a reason, stopped, interrupted)
  const checkOf = (s) => {
    const c = s.local.check
    if (!s.local.saved || !c || c === 'none' || c === 'idle') return null
    const per = s.local.checkMs || 400
    if (c === 'running') {
      const n = Math.min(30, Math.floor((Date.now() - (s.local.checkAt || 0)) / per))
      if (n >= 30) s.local.check = 'done'
      else return { state: 'running', n, total: 30, left_seconds: n >= 1 ? Math.round(((Date.now() - s.local.checkAt) / n) * (30 - n) / 1000) : null, id: s.local.checkAt, model: s.local.model || MODEL.id, reason: null }
    }
    const id = s.local.checkAt || 1
    if (s.local.check === 'done') return { state: 'done', n: 30, total: 30, id, labelled: 28, of: 30, passed: false, model: s.local.model || MODEL.id }
    if (s.local.check === 'failed') return { state: 'failed', n: 3, total: 30, id, reason: s.local.reason || 'stuck', model: s.local.model || MODEL.id }
    if (s.local.check === 'interrupted') return { state: 'interrupted', id, model: s.local.model || MODEL.id }
    return { state: s.local.check, n: 0, total: 30, id, model: s.local.model || MODEL.id }
  }

  const aiState = (s, role) => {
    const held = Object.keys(KEYS).filter((p) => s.keys.has(KEYS[p]))
    const rows = held.map((p) => ({ provider: p, state: s.health[p] === 'rejected' ? 'key_rejected' : s.health[p] === 'no_credit' ? 'no_credit' : 'works' }))
    const localOk = s.local.mode === 'full' || s.local.mode === 'talk_only'
    let state = 'no_key'
    if (rows.some((r) => r.state === 'works') || s.local.mode === 'full') state = 'works'
    else if (rows.some((r) => r.state === 'no_credit')) state = 'no_credit'
    else if (rows.some((r) => r.state === 'key_rejected')) state = 'key_rejected'
    // what a real call said of each key held: nothing until the test call ran (never green for saved alone)
    const keys = Object.fromEntries(held.map((p) => [p, s.tested && s.tested[p] ? s.tested[p] : { state: 'untested', checked_at: null }]))
    return { state, providers: rows, keys, can_add_key: role === 'owner' || role === 'admin',
      local_only: s.local.mode === 'full' && !held.length, local: localOk || s.local.saved ? { mode: s.local.mode, model: s.local.saved ? (s.local.model || MODEL.id) : null } : null, check: checkOf(s) }
  }

  const localState = (s) => {
    const piece = checkOf(s)
    const done = s.local.check === 'done'
    const model = s.local.saved ? (s.local.model || MODEL.id) : ''
    return { saved: s.local.saved, model, name: model || MODEL.name, address: 'http://127.0.0.1:11434', default_address: 'http://127.0.0.1:11434',
      self_hosted: true, allowed: true, chat_on: s.local.mode === 'full', cloud_fallback: !!s.local.fallback, key_set: false,
      check: { state: piece ? piece.state : 'idle', n: piece ? piece.n || 0 : 0, total: 30, left_seconds: piece ? piece.left_seconds ?? null : null, id: piece ? piece.id : null, reason: piece ? piece.reason || null : null,
        tested: { ...TESTED, reached: false, measured: model === 'qwen3.5:9b' ? TESTED.best : null },
        result: done ? { passed: true, summary: { labelled: 30, total: 30, passed: true }, cases: [] }
          : s.local.check === 'failed' && !s.local.reason ? { passed: false, summary: { plain: '6 of 6', actions: '10 of 24' }, cases: [] } : null } }
  }

  const answerFor = (s, text, mine) => {
    const st = aiState(s, 'owner').state
    if (st === 'no_key') return { fail: 'no_model' }
    if (st === 'key_rejected') return { fail: 'key_refused' }
    if (st === 'no_credit') return { fail: 'provider_quota' }
    s.calls += 1
    return { text: `This is the answer to: ${text}` }
  }

  function chatOf(s, cid) {
    if (!s.chats.has(cid)) s.chats.set(cid, { frames: [], listeners: new Set(), seq: 0, requests: [] })
    return s.chats.get(cid)
  }
  function push(chat, frame) {
    chat.frames.push(frame)
    for (const l of chat.listeners) l.write(frameData(frame))
  }
  function runRequest(s, chat, rid, message, origin, originRef, person) {
    const a = answerFor(s, message)
    chat.requests.push({ rid, message, fail: a.fail || null, at: Date.now(), origin })
    const rec = received(++chat.seq, rid, message, { author_id: person, origin, origin_ref: originRef || null })
    push(chat, rec)
    if (a.fail) {
      push(chat, ev(++chat.seq, 'request.state', rid, { state: 'failed', failure: { plain_key: a.fail } }))
      return
    }
    push(chat, ev(++chat.seq, 'request.outcome', rid, { outcome: 'answer' }))
    push(chat, ev(++chat.seq, 'answer.committed', rid, { text: a.text, kind: 'answer', notes: null }))
    push(chat, ev(++chat.seq, 'request.state', rid, { state: 'answered' }))
  }

  async function extra(req, res, url, { personOf, send, fail, readBody, account }) {
    const p = url.pathname
    if (p === '/__dev/set' && req.method === 'POST') {
      const body = (await readBody(req)) || {}
      // a test sets the state of every business now and of every one made later
      if (body.keys) defaults.keys = body.keys
      if (body.health) defaults.health = body.health
      if ('unreachable' in body) defaults.unreachable = !!body.unreachable
      if (body.local) Object.assign(defaults.local, body.local)
      for (const s of spaces.values()) {
        if (body.keys) s.keys = new Set(body.keys)
        if (body.health) s.health = { ...body.health }
        if ('unreachable' in body) s.unreachable = !!body.unreachable
        if (body.keys || body.health) s.tested = {}
        if (body.local) Object.assign(s.local, body.local)
      }
      return send(res, 200, { ok: true }), true
    }
    if (p === '/__dev/state') return send(res, 200, [...spaces.entries()].map(([id, s]) => ({ id, keys: [...s.keys], health: s.health, local: s.local, calls: s.calls, tests: s.tests || 0 }))), true
    if (p === '/__dev/calls') return send(res, 200, { calls: [...spaces.values()].map((s) => s.calls), log }), true
    const person = personOf(req)
    const ws = req.headers['x-kalmex-workspace']
    if (!person || !ws) return false
    const role = account.state.members.get(ws)?.get(person.id)?.role
    if (!role) return false
    const manage = role === 'owner' || role === 'admin'
    const s = space(ws)
    const m = req.method
    if (p === '/workspace/connections' && m === 'GET') {
      return send(res, 200, { connections: Object.values(KEYS).map((name) => ({ name, label: name, group: 'ai', secret: true, set: s.keys.has(name), status: s.keys.has(name) ? 'ok' : null })), can_change: manage,
        vault: { configured: true } }), true
    }
    if (p === '/workspace/connections' && m === 'PUT') {
      if (!manage) return fail(res, 403, 'needs_role', 'Only an owner or admin'), true
      const body = (await readBody(req)) || {}
      for (const [name, value] of Object.entries(body.values || {})) {
        if (value) { s.keys.add(name); const prov = Object.keys(KEYS).find((k) => KEYS[k] === name); if (prov) { delete s.health[prov]; if (s.tested) delete s.tested[prov]; if (String(value).startsWith('nocredit')) s.health[prov] = 'no_credit' } }
        else s.keys.delete(name)
      }
      s.added.push(Date.now())
      return send(res, 200, { connections: Object.values(KEYS).map((name) => ({ name, set: s.keys.has(name) })), can_change: manage }), true
    }
    if (p === '/self-host/check-key' && m === 'POST') {
      const body = (await readBody(req)) || {}
      const key = String(body.key || '')
      if (key.startsWith('slow')) await new Promise((r) => setTimeout(r, 2500))
      const status = key.includes('bad') ? 'rejected' : key.startsWith('down') ? 'unavailable' : 'ok'
      if (status === 'rejected') s.health[body.provider] = 'rejected'
      return send(res, 200, { provider: body.provider, status }), true
    }
    const keyTest = p.match(/^\/ai\/keys\/(anthropic|openai|google)\/test$/)
    if (keyTest && m === 'POST') {
      if (!manage) return fail(res, 403, 'needs_role', 'Only an owner or admin'), true
      const prov = keyTest[1]
      s.tests = (s.tests || 0) + 1
      const word = s.health[prov] === 'rejected' ? 'rejected' : s.health[prov] === 'no_credit' ? 'no_credit' : s.unreachable ? 'unreachable' : 'ok'
      s.tested = { ...(s.tested || {}), [prov]: { state: word, checked_at: new Date().toISOString() } }
      return send(res, 200, { provider: prov, state: word, model: 'stand-in', cost_usd: 0 }), true
    }
    if (p === '/ai/state' && m === 'GET') return send(res, 200, aiState(s, role)), true
    if (p === '/ai/local' && m === 'GET') return send(res, 200, localState(s)), true
    if (p === '/models' && m === 'GET') {
      const view = structuredClone(!s.keys.size ? FIXTURE.empty : s.keys.size === 3 ? FIXTURE.three : FIXTURE.owner)
      for (const row of view.providers) row.held = s.keys.has(KEYS[row.provider])
      view.manages = manage; view.role = role
      const conv = view.kinds.find((k) => k.kind === 'conversation')
      if (s.pick) { conv.values.person = s.pick; conv.resolved = { ...conv.resolved, model: s.pick, layer: 'person' } }
      return send(res, 200, view), true
    }
    const pickRoute = p.match(/^\/models\/(mine|business)\/(\w+)$/)
    if (pickRoute && m === 'PUT') { const b = (await readBody(req)) || {}; s.pick = b.model; return send(res, 200, { level: 'person', kind: pickRoute[2], model: b.model, saved: true }), true }
    if ((p === '/ai/models' && m === 'GET') || (p === '/ai/models/refresh' && m === 'POST')) {
      const names = { anthropic: 'Anthropic', openai: 'OpenAI', google: 'Google' }
      const providers = Object.fromEntries(Object.keys(KEYS).map((k) => [k, { name: names[k], connected: s.keys.has(KEYS[k]), list_read_at: null }]))
      const models = FIXTURE.owner.models.map((x) => ({ id: x.id, name: x.label, provider: x.provider, state: x.status === 'current' ? 'current' : x.status }))
      const refresh = Object.fromEntries(Object.entries(providers).filter(([, v]) => v.connected).map(([id]) => [id, { ok: !s.health[id] }]))
      return send(res, 200, { providers, models, refresh, can_change: manage, cost_currency: 'USD', local_saved: s.local.saved }), true
    }
    if (p === '/ai/requests' && m === 'GET') return send(res, 200, { items: [], next_offset: null, scope: 'business' }), true
    if (p === '/ai/local/check' && m === 'POST') { s.local.check = 'running'; s.local.checkAt = Date.now(); return send(res, 200, localState(s)), true }
    if (p === '/ai/local/check' && m === 'DELETE') { s.local.check = 'stopped'; return send(res, 200, localState(s)), true }
    if (p === '/ai/local/switch' && m === 'PUT') {
      const b = (await readBody(req)) || {}
      if (b.chat_on !== undefined) s.local.mode = b.chat_on ? 'full' : 'talk_only'
      if (b.cloud_fallback !== undefined) s.local.fallback = !!b.cloud_fallback
      return send(res, 200, localState(s)), true
    }
    if (p === '/ai/local/test' && m === 'POST') return send(res, 200, { reply: 'Two plus two is four.', first_word_seconds: 1.9, words_per_second: 31 }), true
    if (p === '/ai/local/detect' && m === 'POST') {
      if (s.local.server === 'none') return send(res, 200, { state: 'nothing', models: [], other: [], count: 0 }), true
      if (s.local.server === 'empty') return send(res, 200, { state: 'found', count: 0, models: [], other: [], runtime: 'Ollama' }), true
      return send(res, 200, { state: 'found', count: 2, models: [MODEL, MODEL9], other: [], cloud_left_out: 0, runtime: 'Ollama', address: 'http://127.0.0.1:11434' }), true
    }
    if (p === '/ai/local' && m === 'PUT') {
      const b = (await readBody(req)) || {}
      s.local.saved = true; s.local.model = b.model || MODEL.id; s.local.check = 'none'
      s.local.mode = s.keys.size ? 'talk_only' : 'full'             // alone it answers at once (backend/routers/ai_models.py _on_when_alone)
      return send(res, 200, localState(s)), true
    }
    if (p === '/ai/local' && m === 'DELETE') { s.local.saved = false; s.local.mode = 'none'; s.local.check = 'none'; return send(res, 200, localState(s)), true }
    if (p === '/history/resume') return send(res, 200, { thread: { id: 'c1' } }), true
    if (p === '/history/threads/c1') return send(res, 200, { id: 'c1', can_write: true, title: 'Chat', started_at: '2026-12-15T10:00:00Z' }), true
    if (p === '/flags') return send(res, 200, { flags: { chat_approvals: 'on' } }), true
    if (p === '/brain/v2/chats' && m === 'POST') return send(res, 201, { id: 'c1' }), true
    const chatRoute = p.match(/^\/brain\/v2\/chats\/([^/]+)\/(stream|requests|state|warm)$/)
    if (chatRoute) {
      const chat = chatOf(s, chatRoute[1])
      if (chatRoute[2] === 'stream') {
        const after = Number(url.searchParams.get('after') || 0)
        res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
        res.write(frameData({ type: 'ready', after: chat.frames.length }))
        for (const f of chat.frames) if (f.seq > after) res.write(frameData(f))
        chat.listeners.add(res)
        const beat = setInterval(() => res.write(': ping\n\n'), 10000)
        res.on('close', () => { clearInterval(beat); chat.listeners.delete(res) })
        return true
      }
      if (chatRoute[2] === 'warm') { res.writeHead(204); res.end(); return true }
      if (chatRoute[2] === 'requests' && m === 'POST') {
        const body = (await readBody(req)) || {}
        const seen = chat.requests.find((r) => r.rid === body.id)
        if (!seen) runRequest(s, chat, body.id, String(body.message || ''), body.origin || 'person', body.origin_ref, person.id)
        return send(res, 202, { request_id: body.id, seq: chat.seq, replay: !!seen, writer: seen ? 'alive' : 'started' }), true
      }
    }
    const resume = p.match(/^\/brain\/v2\/chats\/([^/]+)\/requests\/([^/]+)\/resume$/)
    if (resume && m === 'POST') {
      // the server decides "once": the newest request of the chat, failed for no key, nothing after it, the same id every time
      const chat = chatOf(s, resume[1])
      const last = chat.requests.at(-1)
      const newId = crypto.createHash('sha1').update('resume:' + resume[2]).digest('hex').replace(/^(.{8})(.{4})(.{4})(.{4})(.{12}).*$/, '$1-$2-$3-$4-$5')
      if (chat.requests.some((r) => r.rid === newId)) return send(res, 200, { sent: false, reason: 'already_sent', request_id: newId }), true
      if (!last || last.rid !== resume[2] || !['no_model', 'key_refused', 'provider_quota'].includes(last.fail)) return send(res, 200, { sent: false, reason: 'not_waiting' }), true
      if (aiState(s, role).state !== 'works') return send(res, 200, { sent: false, reason: 'no_working_key' }), true
      runRequest(s, chat, newId, last.message, 'retry', resume[2], person.id)
      return send(res, 200, { sent: true, request_id: newId }), true
    }
    return false
  }

  const start = async () => {
    authServer = createAuthServer({ siteUrl: `http://localhost:${port}`, extra })
    await authServer.listen(authPort)
    const upstream = (target, req, res, path) => {
      const t = new URL(target)
      const headers = { ...req.headers, host: t.host }
      const out = http.request({ hostname: t.hostname, port: t.port, path, method: req.method, headers }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res) })
      out.on('error', () => { if (!res.headersSent) res.writeHead(502); res.end() })
      res.on('close', () => out.destroy())
      req.pipe(out)
    }
    const server = http.createServer((req, res) => {
      const url = req.url
      if (url === '/runtime-config.js') {
        res.writeHead(200, { 'Content-Type': 'application/javascript' })
        res.end('window.KALMEX_SELF_HOST = ' + JSON.stringify({ anonKey: 'local-dev-anon-key' }) + ';')
        return
      }
      if (url.startsWith('/supabase/')) return upstream(`http://127.0.0.1:${authPort}`, req, res, url.slice('/supabase'.length))
      if (url.startsWith('/api/')) return upstream(`http://127.0.0.1:${authPort}`, req, res, url.slice('/api'.length))
      if (url.startsWith('/__dev/')) return upstream(`http://127.0.0.1:${authPort}`, req, res, url)
      return upstream(web, req, res, url)
    })
    server.keepAliveTimeout = 0      // as in local-auth.mjs
    await new Promise((r) => server.listen(port, '127.0.0.1', r))
    return { port, close: async () => { await new Promise((r) => server.close(r)); await authServer.close() }, auth: authServer }
  }
  return { start }
}

const isMain = process.argv[1] && fileURLToPath(import.meta.url).toLowerCase() === process.argv[1].toLowerCase()
if (isMain) {
  const arg = (name, fallback) => { const i = process.argv.indexOf('--' + name); return i > 0 ? process.argv[i + 1] : fallback }
  createStandIn({ port: Number(arg('port', 5201)), web: arg('web', 'http://localhost:5180'), authPort: Number(arg('auth-port', 54410)) }).start()
    .then(({ port }) => console.log(`self-hosted stand-in on http://127.0.0.1:${port}`))
}
