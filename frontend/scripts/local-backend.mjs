// Local stand-in for the backend's routes the app asks for (backend/routers),
// served by the local sign-in stand-in (scripts/local-auth.mjs) on the same port, for development and the
// browser tests. It keeps the rules the real backend enforces, so the app is tested against them:
//   - no token, a bad token or a signed-out session: 401 (code not_signed_in);
//   - a business route names its business in X-Kalmex-Workspace; not a member: 403 (code not_a_member);
// It is NOT the backend: everything lives in memory. Every business is one where nothing happened yet: no AI key, no
// connected account, no work, no task (NOTHING_YET). A chat can be opened and written in; without a key each message
// ends as it does in the real one, with the line that no AI is connected. A business's
// settings and the person's preferences (GET and PUT /workspace/settings,
// GET /workspace/connections, GET and PUT /me/preferences) are kept too, with the same roles (members
// read, owners and admins change); it has no key vault, so the connections list is empty.
// Dev-only extra: GET /__dev/requests  the last 200 backend requests: method, path, whether a token came,
// the X-Kalmex-Workspace header and the subprotocols (what the tests check).
import crypto from 'node:crypto'
import { readFileSync } from 'node:fs'
import { ev, received } from '../src/hud/chat2/eventFakes.mjs'
import { COUNTRY_CODES } from '../src/shell/workspace/regions.js'

// The visual run uses the same authenticated workspace gate as the other local requests.
// Keep this fixture out of ordinary local development.
const reference = process.env.VITE_KALMEX_KIT_REFERENCE === '1'
const deck = reference && JSON.parse(readFileSync(new URL('../../backend/services/deck_sizes.json', import.meta.url), 'utf8'))

function referenceChat(author_id) {
  const week = 'The weekly results are ready.\n\n| Week | Orders |\n| --- | --- |\n| 1 | 41 |\n| 2 | 48 |'
  return [
    received(1, 'fixture', 'Show the weekly results.', { author_id }),
    ev(2, 'request.outcome', 'fixture', { outcome: 'answer' }),
    ev(3, 'answer.committed', 'fixture', { text: week, kind: 'answer' }),
    ev(4, 'request.state', 'fixture', { state: 'answered' }),
    ev(5, 'approval.opened', 'fixture', { approval_id: 'fixture-approval', title: 'Send the weekly report' }),
  ]
}

// GET answers of a business where nothing happened yet, in the shapes of the real routes. `manage`: an owner or admin asks
const PROVIDERS = { anthropic: 'Anthropic', openai: 'OpenAI', google: 'Google' }
const MODELS = JSON.parse(readFileSync(new URL('../test-fixtures/model-views.json', import.meta.url), 'utf8')).empty
const number = (key, values) => ({ key, state: 'ok', incomplete: [], as_of: null, ...values })
const NOTHING_YET = {
  '/ai/state': (manage) => ({ state: 'no_key', providers: [], keys: {}, can_add_key: manage, local_only: false, local: null, check: null }),
  '/ai/local': () => ({ saved: false, model: '', name: '', address: '', default_address: '', self_hosted: false, allowed: false, chat_on: false,
    cloud_fallback: false, key_set: false, check: { state: 'idle', n: 0, total: 30, left_seconds: null, id: null, reason: null, tested: null, result: null } }),
  '/ai/models': (manage) => ({ providers: Object.fromEntries(Object.entries(PROVIDERS).map(([id, name]) => [id, { name, connected: false, list_read_at: null }])),
    models: [], refresh: {}, can_change: manage, cost_currency: 'USD', local_saved: false }),
  '/models': (manage, role) => ({ ...MODELS, manages: manage, role }),
  '/usage': () => ({ scope: 'business', period: new Date().toISOString().slice(0, 8) + '01', timezone: 'UTC', spent_usd: 0, reserved_usd: 0,
    cap_usd: 25, cap_is_default: true, cap_reached: false, by_feature: [], by_provider: [], cost_currency: 'USD' }),
  '/background/jobs': () => ({ items: [], running: 0, waiting_approval: 0, cut: false, scope: 'person' }),
  '/background/open-items': () => ({ recorded: true, count: 0, rows: [], cut: false }),
  '/background/actions': () => ({ recorded: true, scope: 'person', count: 0, counts: { done: 0, waiting: 0, failed: 0, not_confirmed: 0 },
    needs_you: 0, cut: false, rows: [], next_offset: null, finished_since: 0, failed_since: 0 }),
  '/history/results': () => ({ results: [], offset: 0, limit: 20, next_offset: null }),
  '/chats/trash': () => [],
  '/profile/picture': () => ({ picture: null }),
  '/tasks': () => ({ tasks: [], next: null }),
  '/deck/today': () => ({ as_of: new Date().toISOString(), timezone: 'UTC', day: [], numbers: [number('mails', { state: 'connect' }),
    number('calendar', { state: 'connect' }), number('tasks', { count: 0, late: 0, first_late: null, next: null }),
    number('waiting', { count: 0, kinds: [], newest: null }), number('ai_cost', { today_usd: 0, month_usd: 0, limit_usd: 25 })] }),
  '/deck/mails': () => ({ state: 'connect', rows: [], more: false, incomplete: [], as_of: null }),
  '/brain/v2/sites': () => ({}),
}

export const WORKSPACE_HEADER = 'x-kalmex-workspace'

export function createAccountApi({ personOf }) {
  const workspaces = new Map()          // id -> { id, name, createdAt }
  const members = new Map()             // workspace id -> Map(person id -> { role, joinedAt, lastUsedAt })
  const lastUsed = new Map()            // person id -> workspace id
  const settings = new Map()            // workspace id -> its settings
  const preferences = new Map()         // person id -> { language, sounds, layout }
  const requests = []
  const chats = new Map()               // chat id -> { id, workspace, person, title, started_at, frames, listeners }
  const lines = new Set()               // the open event streams, ended by reset()
  const frameData = frame => 'data: ' + JSON.stringify(frame) + '\n\n'
  const openLine = (res, first) => {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
    for (const frame of first) res.write(frameData(frame))
    lines.add(res)
    const heartbeat = setInterval(() => res.write(': ping\n\n'), 10000)
    res.on('close', () => { clearInterval(heartbeat); lines.delete(res) })
  }
  const follow = (res, chat, after) => {
    openLine(res, [{ type: 'ready', after: chat.frames.length }, ...chat.frames.filter(frame => frame.seq > after)])
    chat.listeners.add(res)
    res.on('close', () => chat.listeners.delete(res))
  }
  const push = (chat, frame) => {
    chat.frames.push(frame)
    for (const listener of chat.listeners) listener.write(frameData(frame))
  }

  const send = (res, status, body) => {
    res.writeHead(status, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify(body))
  }
  const fail = (res, status, detail, code = '') => send(res, status, { detail, code })
  const readBody = (req) => new Promise((resolve) => {
    let raw = ''
    req.on('data', (c) => { raw += c; if (raw.length > 1e6) req.destroy() })
    req.on('end', () => { try { resolve(raw ? JSON.parse(raw) : {}) } catch { resolve(null) } })
  })
  const roleOf = (wsId, personId) => members.get(wsId)?.get(personId)?.role || null
  const listFor = (personId) => [...members.entries()].filter(([, m]) => m.has(personId)).map(([id, m]) => {
    const me = m.get(personId)
    return { id, name: workspaces.get(id).name, role: me.role, last_used_at: me.lastUsedAt, member_count: m.size }
  })
  const use = (wsId, personId) => {
    const m = members.get(wsId)?.get(personId)
    if (m) m.lastUsedAt = new Date().toISOString()
    lastUsed.set(personId, wsId)
  }
  const START = { timezone: 'UTC', currency: 'USD', report_currency: null, language: 'en', country: null, week_start: 'monday',
    business: {}, report_recipients: [] }
  const settingsView = (wsId, role) => ({
    settings: settings.get(wsId) || { ...START },
    options: { presets: [], languages: [{ code: 'en', name: 'English', native: 'English', dir: 'ltr' }], countries: COUNTRY_CODES, currencies: [], week_starts: ['monday', 'sunday', 'saturday'] },
    role, can_change: role === 'owner' || role === 'admin',
    vault: { configured: false, problem: 'the local stand-in has no key vault' }
  })
  const create = (name, personId, start = {}) => {
    const id = crypto.randomUUID()
    const now = new Date().toISOString()
    workspaces.set(id, { id, name, createdAt: now })
    members.set(id, new Map([[personId, { role: 'owner', joinedAt: now, lastUsedAt: now }]]))
    lastUsed.set(personId, id)
    const s = { ...START }
    for (const k of ['timezone', 'currency', 'country']) if (typeof start[k] === 'string' && start[k]) s[k] = start[k]
    settings.set(id, s)
    return id
  }
  const nameOk = (name) => typeof name === 'string' && name.trim().length >= 1 && name.trim().length <= 120

  /** The person's chats: the list, one to open, a new one, its event stream and a message in it. */
  async function chatRoute(req, res, url, workspace, person) {
    const route = `${req.method} ${url.pathname}`
    const mine = [...chats.values()].filter((c) => c.workspace === workspace && c.person === person).reverse()
    const head = ({ id, title, started_at, frames }) => ({ id, title, kind: 'chat', title_custom: false, started_at, last_message_at: started_at, closed_at: null,
      summary: '', author_id: person, mine: true, shared: false, shared_at: null, can_write: true, has_messages: frames.length > 0, open_items: {}, marks: [] })
    if (route === 'GET /history/threads') {
      const written = mine.filter((c) => c.frames.length)
      return send(res, 200, { threads: written.map(head), offset: 0, limit: 20, next_offset: null }), true
    }
    if (route === 'GET /history/resume') return send(res, 200, { thread: mine[0] ? head(mine[0]) : null }), true
    if (route === 'POST /brain/v2/chats') {
      const id = crypto.randomUUID()
      chats.set(id, { id, workspace, person, title: 'New chat', started_at: new Date().toISOString(), frames: [], listeners: new Set() })
      return send(res, 201, { conversation_id: id }), true
    }
    const [, id, what] = url.pathname.match(/^\/(?:history\/threads|brain\/v2\/chats)\/([^/]+)(?:\/(\w+))?$/) || []
    const chat = mine.find((c) => c.id === id)
    if (!chat) return false
    if (route === `GET /history/threads/${id}`) return send(res, 200, head(chat)), true
    if (route === `GET /brain/v2/chats/${id}/stream`) return follow(res, chat, Number(url.searchParams.get('after') || 0)), true
    if (what === 'pictures' && req.method === 'GET') return send(res, 200, []), true
    if (what === 'warm') return res.writeHead(204).end(), true
    if (what === 'requests' && req.method === 'POST') {
      const body = await readBody(req) || {}
      const at = chat.frames.length + 1
      const known = chat.frames.find((frame) => frame.request_id === body.id)
      if (!known) {
        push(chat, received(at, body.id, String(body.message || ''), { author_id: person }))
        push(chat, ev(at + 1, 'request.state', body.id, { state: 'failed', failure: { plain_key: 'no_model' } }))      // no AI key
      }
      return send(res, 202, { request_id: body.id, seq: known ? known.seq : at, replay: !!known, writer: known ? 'alive' : 'started' }), true
    }
    return false
  }

  /** Answer a backend request; false when the path is not one of these routes. */
  async function handle(req, res, url) {
    const path = url.pathname
    if (path === '/__dev/requests' && req.method === 'GET') return send(res, 200, requests), true
    const account = path === '/account/me' || path === '/account/devices' || path === '/workspaces' || path === '/workspaces/switch' || path === '/workspaces/deleted'
    const business = /^\/workspaces\/[0-9a-f-]{36}$/.test(path)
    const known = account || business || path.startsWith('/brain/') || path.startsWith('/account/') || path.startsWith('/history/')
      || path.startsWith('/workspace/') || path === '/flags' || path === '/me/preferences' || path === '/system-check/run' || path in NOTHING_YET
    if (!known && !reference) return false

    requests.push({ method: req.method, path, token: /^Bearer\s+\S+/i.test(req.headers.authorization || ''),
      workspace: req.headers[WORKSPACE_HEADER] || null, at: Date.now() })
    if (requests.length > 200) requests.shift()

    // the gate: a signed-in person, before any route
    const person = personOf(req)
    if (!person) return fail(res, 401, 'Not signed in', 'not_signed_in'), true
    if (reference && !account && !business && path !== '/me/preferences' && !path.startsWith('/workspace/')) {
      const workspace = req.headers[WORKSPACE_HEADER]
      if (!roleOf(workspace, person.id)) return fail(res, 403, 'Not a member', 'not_a_member'), true
      const key = workspace + ':' + person.id
      if (!chats.has(key)) chats.set(key, { frames: referenceChat(person.id), listeners: new Set() })
      const chat = chats.get(key), { frames } = chat
      const route = req.method + ' ' + path
      if (route === 'POST /decks/main') return send(res, 200, {
        id: 'main', revision: 1, sizes: deck.kinds, grid: deck.grid, can_undo: false,
        layout: { schema: 1, widgets: [
          { id: 'sample', kind: 'number', metric: 'sample.number', x: 0, y: 0, w: 6, h: 1, tone: 'default' },
        ] },
      }), true
      if (route === 'GET /metrics') return send(res, 200, { metrics: [] }), true
      if (route === 'GET /flags') return send(res, 200, { flags: { chat_approvals: 'on' } }), true
      if (route === 'GET /models') return send(res, 200, { models: [{ id: 'fixture-model', label: 'Fixture model' }],
        providers: [], kinds: [{ kind: 'conversation', resolved: { model: 'fixture-model' } }] }), true
      if (route === 'GET /history/resume') return send(res, 200, { thread: { id: 'fixture-chat' } }), true
      if (route === 'GET /history/threads/fixture-chat') return send(res, 200,
        { id: 'fixture-chat', can_write: true, title: 'Fixture chat', started_at: '2026-11-13T18:03:00Z' }), true
      if (route === 'GET /brain/v2/chats/fixture-chat/stream') {
        follow(res, chat, Number(url.searchParams.get('after') || 0))
        return true
      }
      if (route === 'POST /brain/v2/approvals/fixture-approval/decide') {
        const body = await readBody(req)
        if (body?.approve !== true || frames.some(frame => frame.type === 'approval.decided')) return fail(res, 409, 'Unexpected decision'), true
        push(chat, ev(frames.length + 1, 'approval.decided', 'fixture', { approval_id: 'fixture-approval', state: 'approved' }))
        return send(res, 200, { ok: true }), true
      }
      return fail(res, 404, 'Not found'), true
    }
    if (path === '/account/me' && req.method === 'GET') {
      const list = listFor(person.id)
      const headerWs = req.headers[WORKSPACE_HEADER]
      const activeId = (headerWs && roleOf(headerWs, person.id) && headerWs) || lastUsed.get(person.id) || null
      const active = activeId && roleOf(activeId, person.id) ? { id: activeId, name: workspaces.get(activeId).name, role: roleOf(activeId, person.id) } : null
      return send(res, 200, { person_id: person.id, email: person.email, active, workspaces: list }), true
    }
    if (path === '/account/devices' && req.method === 'POST') return send(res, 200, { known: true, first: false, alerted: false }), true
    if (path === '/workspaces/deleted' && req.method === 'GET') return send(res, 200, { workspaces: [] }), true
    if (path === '/workspaces' && req.method === 'GET') return send(res, 200, { workspaces: listFor(person.id), active: lastUsed.get(person.id) || null }), true
    if (path === '/workspaces' && req.method === 'POST') {
      const body = await readBody(req) || {}
      if (!nameOk(body.name)) return fail(res, 422, 'Write the name of the business.'), true
      const id = create(body.name.trim(), person.id, body)
      return send(res, 201, { id, name: body.name.trim(), role: 'owner' }), true
    }
    if (path === '/workspaces/switch' && req.method === 'POST') {
      const body = await readBody(req) || {}
      const role = roleOf(String(body.workspace_id || ''), person.id)
      if (!role) return fail(res, 403, 'You are not a member of this business', 'not_a_member'), true
      use(body.workspace_id, person.id)
      return send(res, 200, { active: { id: body.workspace_id, name: workspaces.get(body.workspace_id).name, role } }), true
    }
    if (path === '/me/preferences') {
      const mine = preferences.get(person.id) || { language: null, sounds: {}, layout: {} }
      if (req.method === 'GET') return send(res, 200, mine), true
      if (req.method === 'PUT') {
        const body = await readBody(req) || {}
        const next = { ...mine }
        if ('language' in body) next.language = body.language || null
        if (body.sounds && typeof body.sounds === 'object') next.sounds = body.sounds
        if (body.layout && typeof body.layout === 'object') next.layout = body.layout
        preferences.set(person.id, next)
        return send(res, 200, next), true
      }
    }
    if (!business) {
      // everything else is of one business: the one named in the header, and the person must belong to it
      const headerWs = req.headers[WORKSPACE_HEADER]
      const myRole = headerWs ? roleOf(headerWs, person.id) : null
      if (!myRole) return fail(res, 403, 'You are not a member of this business', 'not_a_member'), true
      const manage = myRole === 'owner' || myRole === 'admin'
      if (path === '/flags' && req.method === 'GET') return send(res, 200, { flags: {} }), true
      if (path === '/workspace/settings' && req.method === 'GET') return send(res, 200, settingsView(headerWs, myRole)), true
      if (path === '/workspace/settings' && req.method === 'PUT') {
        if (!manage) return fail(res, 403, 'Only an owner or admin of this business can change this', 'needs_role'), true
        const body = await readBody(req) || {}
        const s = { ...(settings.get(headerWs) || START) }
        for (const k of Object.keys(START)) if (k in body) s[k] = body[k]
        if (typeof s.report_recipients === 'string') s.report_recipients = s.report_recipients.split(',').map((x) => x.trim()).filter(Boolean)
        settings.set(headerWs, s)
        return send(res, 200, settingsView(headerWs, myRole)), true
      }
      if (path === '/workspace/connections' && req.method === 'GET') {
        return send(res, 200, { connections: [], can_change: manage, vault: settingsView(headerWs, myRole).vault }), true
      }
      if (path in NOTHING_YET && req.method === 'GET') return send(res, 200, NOTHING_YET[path](manage, myRole)), true
      // the live line says only that something changed, and here nothing does
      if (path === '/brain/v2/live' && req.method === 'GET') return openLine(res, [{ type: 'ready', after: 0 }]), true
      if (path === '/system-check/run' && req.method === 'POST') {
        return send(res, 200, [{ key: 'service', state: 'ok', words: 'Local stand-in', action: 'service' }]), true
      }
      if (await chatRoute(req, res, url, headerWs, person.id)) return true
      return fail(res, 404, 'Not found'), true
    }

    if (business) {
      const [, , wsId] = path.split('/')
      // the business a request acts on is the one it names in its header, and it must be that one
      const headerWs = req.headers[WORKSPACE_HEADER]
      const myRole = roleOf(wsId, person.id)
      if (!headerWs || !roleOf(headerWs, person.id)) return fail(res, 403, 'You are not a member of this business', 'not_a_member'), true
      if (headerWs !== wsId) return fail(res, 403, 'Switch to this business first'), true
      if (!myRole) return fail(res, 403, 'You are not a member of this business', 'not_a_member'), true
      const manage = myRole === 'owner' || myRole === 'admin'
      const ws = workspaces.get(wsId)
      if (req.method === 'GET') return send(res, 200, { id: wsId, name: ws.name, role: myRole }), true
      if (req.method === 'PATCH') {
        if (!manage) return fail(res, 403, 'Only owners and admins can do this'), true
        const body = await readBody(req) || {}
        if (!nameOk(body.name)) return fail(res, 422, 'Write the name of the business.'), true
        ws.name = body.name.trim()
        return send(res, 200, { id: wsId, name: ws.name }), true
      }
      return fail(res, 404, 'Not found'), true
    }
    return fail(res, 404, 'Not found'), true
  }

  function reset() {
    for (const line of lines) line.end()
    chats.clear(); workspaces.clear(); members.clear(); lastUsed.clear(); settings.clear(); preferences.clear(); requests.length = 0
  }
  return { handle, reset, state: { workspaces, members, requests } }
}
