// Connected accounts in the shell: the requests go through the shell's backend client,
// the provider's answer is read from the URL fragment only, the states map to kit chips, the window is built
// from kit parts only, and every word of it is in English and Hebrew (right to left).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { businessOfState, createConnectionsClient, FAILURE_CODES, isReason, keepNotice, knownFailure, LOST_ACCESS, NOTICE_KEY, noticeRefusal,
  noticeText, offersReconnect, PROBLEMS, providerName, readReturn, abilityWords, accountRows, providerAsks, reconnectNotices, RETURN_CODES, serviceMark, serviceWords, stateChip, takeNotice } from './connectionsClient.js'
import { refusalKey, refusalOf } from '../backend/refusal.js'
import { WAITING_FOR_THE_LANGUAGE_SYSTEM } from '../i18n/englishOnly.js'
// a refused request, as the window says it: the shared selection with the connection codes first
const problemText = (t, e, fallback = 'ws.conn.notice.failed') => refusalOf(t, e, fallback, { source: 'connection' }).text
// a notice as the window says it: a failed one is a refusal, the others are plain notices
const said = (t, notice) => (noticeRefusal(t, notice) || { text: noticeText(t, notice) }).text

const HERE = dirname(fileURLToPath(import.meta.url))
const LOCALES = join(HERE, '..', 'i18n', 'locales')
const en = JSON.parse(readFileSync(join(LOCALES, 'en.json'), 'utf8'))
const he = JSON.parse(readFileSync(join(LOCALES, 'he.json'), 'utf8'))
const holes = (s) => (String(s).match(/\{\{?\w+\}?\}/g) || []).sort().join()

function fakeBackend(answers = {}) {
  const calls = []
  return {
    calls,
    async json(path, init = {}) {
      calls.push({ path, method: init.method || 'GET', workspace: init.workspace !== false, body: init.body ? JSON.parse(init.body) : null })
      const answer = answers[`${init.method || 'GET'} ${path}`]
      if (answer instanceof Error) throw answer
      return answer
    }
  }
}

test('every connection request goes through the backend client and names the open business', async () => {
  const backend = fakeBackend()
  const c = createConnectionsClient({ backend })
  const id = '0f0e0d0c-0b0a-4908-8706-050403020100'
  await c.list()
  await c.start('google', ['mail'])
  await c.reconnect(id)
  await c.complete({ state: 's', code: 'c' })
  await c.check(id)
  await c.disconnect(id)
  await c.disconnect(id, { force: true })
  assert.deepEqual(backend.calls.map((x) => `${x.method} ${x.path}`), [
    'GET /connections', 'POST /connections/start', `POST /connections/${id}/reconnect`, 'POST /connections/oauth/complete',
    `POST /connections/${id}/check`, `DELETE /connections/${id}`, `DELETE /connections/${id}?force=true`])
  assert.ok(backend.calls.every((x) => x.workspace))
  // Connect asks for no name: the connection is named after the account that signs in
  assert.deepEqual(backend.calls[1].body, { provider: 'google', services: ['mail'] })
})

test("the provider's answer is read from the fragment, only its three keys, and names its business", () => {
  const ws = '0f0e0d0c-0b0a-4908-8706-050403020100'
  const state = `${ws}.${'x'.repeat(43)}`
  assert.deepEqual(readReturn(`#state=${state}&code=4%2F0Abc&scope=email&authuser=0`), { state, code: '4/0Abc' })
  assert.deepEqual(readReturn('#error=access_denied&state=abc'), { state: 'abc', error: 'access_denied' })
  assert.deepEqual(readReturn(''), {})
  assert.equal(businessOfState(state), ws)
  assert.equal(businessOfState('not-a-state'), '')
})

test('states are kit chips: connected done, needs reconnecting needs, a problem failed', () => {
  assert.equal(stateChip('connected'), 'done')
  assert.equal(stateChip('needs_reconnect'), 'needs')
  assert.equal(stateChip('error'), 'failed')
  assert.equal(stateChip('anything else'), 'info')
})

test('Reconnect is offered only for lost access, in the window and in the chat (S23 follow-up)', async () => {
  assert.equal(offersReconnect({ status: 'needs_reconnect', status_reason: 'revoked_or_expired' }), true)
  assert.equal(offersReconnect({ status: 'error', status_reason: 'rate_limited' }), false)
  assert.equal(offersReconnect({ status: 'error', status_reason: 'api_disabled' }), false)
  assert.equal(offersReconnect({ status: 'connected', status_reason: 'rate_limited' }), false)
  const a = '0f0e0d0c-0b0a-4908-8706-050403020100'
  const b = '1f0e0d0c-0b0a-4908-8706-050403020100'
  const notices = [{ connection_id: a, kind: 'needs_reconnect', label: 'Sales' },
    { connection_id: a, kind: 'needs_reconnect', label: 'Sales' }, { connection_id: b, kind: 'unavailable', reason: 'rate_limited' },
    { connection_id: b, kind: 'partial' }]
  assert.deepEqual(reconnectNotices(notices).map((n) => n.connection_id), [a])
  assert.deepEqual(reconnectNotices(undefined), [])
  const window_ = readFileSync(join(HERE, 'ConnectionsWindow.jsx'), 'utf8')
  assert.match(window_, /const action = !canChange \|\| item\.status === 'connected' \? null : lost \? \(/)
})

test('every reason code the backend sends has its sentence in English and Hebrew', () => {
  for (const reason of [...LOST_ACCESS, ...PROBLEMS]) {
    assert.ok(isReason(reason) && en[refusalKey(reason, 'connection')], reason)
    assert.ok(he[`ws.conn.reason.${reason}`], reason)
  }
  assert.equal(isReason('something new'), false)
  const base = readFileSync(join(HERE, '..', '..', '..', '..', 'backend', 'services', 'connectors', 'base.py'), 'utf8')
  const list = (name) => [...base.match(new RegExp(`${name} = \\(([^)]*)\\)`))[1].matchAll(/'(\w+)'/g)].map((m) => m[1])
  assert.deepEqual(list('LOST_ACCESS'), LOST_ACCESS)
  assert.deepEqual(list('PROBLEMS'), PROBLEMS)
})

test('every connector provider and service has English words', () => {
  const connectors = join(HERE, '..', '..', '..', '..', 'backend', 'services', 'connectors')
  for (const name of readdirSync(connectors).filter((filename) => filename.endsWith('.py'))) {
    const source = readFileSync(join(connectors, name), 'utf8')
    for (const [, key] of source.matchAll(/^\s*provider\s*=\s*['"]([\w-]+)['"]/gm)) {
      assert.ok(en['ws.conn.provider.' + key], name + ': missing provider words for ' + key)
    }
    for (const [, key] of source.matchAll(/\bService\(\s*['"]([\w-]+)['"]/g)) {
      assert.ok(en['ws.conn.service.' + key], name + ': missing service words for ' + key)
    }
  }
})

test('the Connections window reads provider names from the words file by key', () => {
  const source = readFileSync(join(HERE, 'ConnectionsWindow.jsx'), 'utf8')
  assert.doesNotMatch(source, /\bprovider\??\.label\b/)
  assert.doesNotMatch(source.replaceAll('providerName(t, item.provider)', ''), /\bitem\.provider\b/)
  assert.match(source, /providerName\(t, provider\.provider\)/)
  assert.equal(providerName((key) => en[key], 'google'), 'Google')
})

test('the window and the return page are kit parts only: no styles, no classes, no colours', () => {
  for (const name of ['ConnectionsWindow.jsx', 'ConnectionReturn.jsx', 'GoogleSetup.jsx']) {
    const src = readFileSync(join(HERE, name), 'utf8')
    assert.doesNotMatch(src, /style=\{|className=|#[0-9a-f]{3,8}\b|rgba?\(/i, name)
    const tags = [...src.matchAll(/<([A-Z]\w*)/g)].map((m) => m[1])
    const kit = new Set(['Data', 'Window', 'Hint', 'Chip', 'Button', 'Cluster', 'Note', 'Page', 'Section', 'FormRow', 'Menu', 'MenuFold', 'MenuItem',
      'ProviderMark', 'Problems', 'Refusal', 'RefusalText', 'AccountRow', 'GoogleSetup',
      'DocumentLink', 'Field', 'Guide', 'GuideCopy', 'GuideStep', 'QuietButton', 'Stack', 'WindowFoot'])
    assert.deepEqual([...new Set(tags.filter((t) => !kit.has(t)))], [], name)
  }
})

test('every word of the connections screens is in Hebrew, with the same placeholders', () => {
  // a key waiting for the language system (englishOnly.js) has no Hebrew yet by the owner's rule of 13 Nov
  const mine = Object.keys(en).filter((k) => (k.startsWith('ws.conn.') || k === 'ws.biz.connections')
    && !WAITING_FOR_THE_LANGUAGE_SYSTEM.includes(k))
  assert.ok(mine.length >= 45, String(mine.length))
  const words = (k) => /[A-Za-z]/.test(String(en[k]).replace(/\{\{\w+\}\}/g, ''))    // not only placeholders
  assert.deepEqual(mine.filter((k) => !he[k] || (words(k) && !/[֐-׿]/.test(he[k]))), [])
  assert.deepEqual(mine.filter((k) => holes(he[k]) !== holes(en[k])), [])
})

test('Hebrew is offered and runs right to left', async () => {
  const source = readFileSync(join(HERE, '..', 'i18n', 'registry.js'), 'utf8')
  assert.match(source, /code: 'he', native: 'עברית', dir: 'rtl'/)
  const { default: i18next } = await import('i18next')
  const i = i18next.createInstance()
  await i.init({ lng: 'he', fallbackLng: 'en', keySeparator: false, nsSeparator: false, interpolation: { escapeValue: false },
    resources: { en: { translation: en }, he: { translation: he } } })
  assert.equal(i.dir('he'), 'rtl')
  assert.equal(i.t('ws.conn.state.needs_reconnect'), he['ws.conn.state.needs_reconnect'])
  assert.equal(i.t('ws.conn.notice.connected', { label: 'תיבת המכירות' }), he['ws.conn.notice.connected'].replace('{{label}}', 'תיבת המכירות'))
})

test('the return notice keeps a sentence key and is said in the language shown when the window opens', async () => {
  const store = new Map()
  globalThis.sessionStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k) }
  try {
    const { default: i18next } = await import('i18next')
    const i = i18next.createInstance()
    await i.init({ lng: 'en', fallbackLng: 'en', keySeparator: false, nsSeparator: false, interpolation: { escapeValue: false },
      resources: { en: { translation: en }, he: { translation: he } } })
    const t = i.t.bind(i)
    keepNotice({ kind: 'failed', code: 'return_no_answer' })                       // stored on the English return page
    assert.equal(said(t, JSON.parse(store.get(NOTICE_KEY))), en['ws.conn.return.noAnswer'])
    assert.doesNotMatch(store.get(NOTICE_KEY), /provider sent/)                     // the code, not the sentence
    await i.changeLanguage('he')                                                    // then the person switches to Hebrew
    const notice = takeNotice()
    assert.equal(said(t, notice), he['ws.conn.return.noAnswer'])
    assert.equal(takeNotice(), null)                                                // shown once, then gone
    keepNotice({ kind: 'failed', code: 'return_other_business' })
    assert.equal(said(t, takeNotice()), he['ws.conn.return.otherBusiness'])
    keepNotice({ kind: 'connected', label: 'Sales' })
    assert.equal(said(t, takeNotice()), he['ws.conn.notice.connected'].replace('{{label}}', 'Sales'))
    keepNotice({ kind: 'failed', key: 'auth.anything.else' })                       // only codes, never a key or a sentence
    assert.equal(said(t, takeNotice()), he['ws.conn.notice.failed'])
    for (const code of RETURN_CODES) assert.ok(en[refusalKey(code, 'connection')] && he[refusalKey(code, 'connection')], code)
  } finally { delete globalThis.sessionStorage }
})

test('a failed sign-in keeps only its error code and says it in a translated sentence, never the backend text', async () => {
  const store = new Map()
  globalThis.sessionStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k) }
  try {
    const { default: i18next } = await import('i18next')
    const i = i18next.createInstance()
    await i.init({ lng: 'he', fallbackLng: 'en', keySeparator: false, nsSeparator: false, interpolation: { escapeValue: false },
      resources: { en: { translation: en }, he: { translation: he } } })
    const t = i.t.bind(i)
    const raw = 'its database service key is not set'
    // the return page hands on what the backend client threw: an Error with the backend's detail and its code
    keepNotice({ kind: 'failed', code: 'not_configured', text: raw, message: raw })
    assert.doesNotMatch(store.get(NOTICE_KEY), /service key|database/)               // the text is never kept
    assert.deepEqual(JSON.parse(store.get(NOTICE_KEY)), { kind: 'failed', code: 'not_configured' })
    assert.equal(said(t, takeNotice()), he['ws.conn.reason.not_configured'])
    keepNotice({ kind: 'failed', code: 'expired' })
    await i.changeLanguage('en')
    assert.equal(said(t, takeNotice()), en['ws.conn.reason.expired'])
    // an unknown code, no code, or a stored notice that still carries text: the generic failed sentence
    for (const notice of [{ kind: 'failed', code: 'something_new' }, { kind: 'failed' }, { kind: 'failed', text: raw },
      { kind: 'failed', code: '__proto__' }]) {
      keepNotice(notice)
      assert.equal(said(t, takeNotice()), en['ws.conn.notice.failed'])
      assert.equal(said(t, notice), en['ws.conn.notice.failed'])
    }
  } finally { delete globalThis.sessionStorage }
})

test('every failure code the backend sends when finishing a sign-in has an English and a Hebrew sentence', () => {
  const backend = join(HERE, '..', '..', '..', '..', 'backend')
  const router = readFileSync(join(backend, 'routers', 'connections.py'), 'utf8')
  const flow = readFileSync(join(backend, 'services', 'connectors', 'flow.py'), 'utf8')
  const finishing = flow.slice(flow.indexOf('def _claim('), flow.indexOf('def disconnect('))
  const sent = new Set([...router.matchAll(/'code': '(\w+)'/g), ...finishing.matchAll(/ConnectFailed\('(\w+)'/g)].map((m) => m[1]))
  assert.ok(sent.has('not_configured') && sent.has('expired') && sent.has('other_account'), [...sent].join())
  assert.deepEqual([...sent].filter((c) => !knownFailure(c)), [])
  for (const code of FAILURE_CODES) {
    // a key waiting for the language system (englishOnly.js) has no Hebrew yet (owner's rule of 13 Nov)
    const waiting = WAITING_FOR_THE_LANGUAGE_SYSTEM.includes(`ws.conn.reason.${code}`)
    assert.ok(en[`ws.conn.reason.${code}`] && (he[`ws.conn.reason.${code}`] || waiting), code)
    assert.equal(refusalKey(code, 'connection'), `ws.conn.reason.${code}`)
  }
  assert.equal(knownFailure('anything_else'), false)
  assert.equal(knownFailure(undefined), false)
  // the return page passes the code on, not the error's message
  const page = readFileSync(join(HERE, 'ConnectionReturn.jsx'), 'utf8')
  assert.doesNotMatch(page, /e\.message|text:/)
  assert.match(page, /code: e && e\.code/)
})

test('Connect, Reconnect and the other controls say a refusal in a translated sentence from its code, never the backend text', async () => {
  const { default: i18next } = await import('i18next')
  const i = i18next.createInstance()
  await i.init({ lng: 'he', fallbackLng: 'en', keySeparator: false, nsSeparator: false, interpolation: { escapeValue: false },
    resources: { en: { translation: en }, he: { translation: he } } })
  const t = i.t.bind(i)
  const refused = (code, message) => Object.assign(new Error(message), { code })
  // NotConfigured's raw words (connectors/flow.py, google.py) and a lost-access code, as the backend client throws them
  const raw = 'database service key is not set; check the client id and secret'
  const backend = fakeBackend({ 'POST /connections/start': refused('not_configured', raw),
    'POST /connections/c1/reconnect': refused('needs_role', raw) })
  const c = createConnectionsClient({ backend })
  const said = []
  for (const run of [() => c.start('google', ['mail']), () => c.reconnect('c1')]) {
    try { await run() } catch (e) { said.push(problemText(t, e)) }
  }
  assert.deepEqual(said, [he['ws.conn.reason.not_configured'], he['ws.conn.reason.needs_role']])
  assert.equal(problemText(t, refused('revoked_or_expired', raw)), he['ws.conn.reason.revoked_or_expired'])
  // an unknown code, no code, or no error at all: the generic failed sentence (or the given one), never the text
  for (const e of [refused('something_new', raw), new Error(raw), refused('__proto__', raw), null]) {
    assert.equal(problemText(t, e), he['ws.conn.notice.failed'])
    assert.equal(problemText(t, e, 'ws.conn.loadFailed'), he['ws.conn.loadFailed'])
  }
  await i.changeLanguage('en')
  assert.equal(problemText(t, refused('not_configured', raw)), en['ws.conn.reason.not_configured'])
  // the window never shows an error's message: every refusal goes through the shared selection
  const win = readFileSync(join(HERE, 'ConnectionsWindow.jsx'), 'utf8')
  assert.doesNotMatch(win, /\.message/)
  assert.equal((win.match(/refusalOf\(t, e, /g) || []).length, 2)
})

// S23 - CONNECTIONS-LIST: the window is an explicit list of services, drawn from the connection table itself. The table
// is the abilities table (backend/services/brain/data/abilities.json): `connectable` names the provider whose connection
// makes a tool live, `connection_services` its service. backend/tests/test_connections_list.py proves the backend sends
// exactly these services and tools; here the screen side: the words of every row and the window's own source.
const BACKEND = join(HERE, '..', '..', '..', '..', 'backend')
const table = JSON.parse(readFileSync(join(BACKEND, 'services', 'brain', 'data', 'abilities.json'), 'utf8'))
const liveTools = (provider) => Object.keys(table.connectable).filter((tool) => table.connectable[tool] === provider)

// owner's remark of 26 Dec 2026 ("you are using too much text explanations"): a word or two for an ability, never a sentence
test('every live tool of a listed service has its word, no word names a tool that is not live, and none is a sentence', () => {
  // a tool is on a row when a connection makes it live (connectable) or extends it (connection_extends: drafts)
  const live = [...Object.keys(table.connectable), ...Object.keys(table.connection_extends || {})]
  assert.ok(live.length > 0)
  assert.deepEqual(Object.keys(table.connection_services).sort(), [...live].sort())
  for (const tool of live) assert.ok(en[`ws.conn.tool.${tool}`]?.trim(), `a live tool without its line: ${tool}`)
  const lines = Object.keys(en).filter((k) => k.startsWith('ws.conn.tool.')).map((k) => k.slice('ws.conn.tool.'.length))
  assert.deepEqual(lines.filter((tool) => !live.includes(tool)), [], 'a line names a tool that is not live')
  for (const key of Object.keys(en).filter((k) => /^ws\.conn\.(tool|toolAuto|toolSecond|lost|state|connect$|reconnect$|check$|disconnect$)/.test(k))) {
    assert.ok(en[key].split(' ').length <= 4 && !/[.:!?]/.test(en[key]), `${key} explains: ${en[key]}`)
  }
  assert.deepEqual(Object.keys(en).filter((k) => /^ws\.conn\.(try|never|servesOwner|writesElsewhere|toolOff)\./.test(k)), [], 'an explaining line is back')
  // every listed service has its name
  for (const service of new Set(Object.values(table.connection_services))) assert.ok(en[`ws.conn.service.${service}`]?.trim(), service)
  // Gmail and Google Calendar have live tools (GMAIL-CALENDAR landed); drafts are part of the Gmail row
  assert.deepEqual([...new Set(liveTools('google').map((tool) => table.connection_services[tool]))].sort(), ['calendar', 'mail'])
  assert.equal(table.connection_services.draft_message, 'mail')
  assert.ok(!Object.values(table.connection_services).includes('drafts'), 'drafts listed as a service of their own')
})

test("the window draws every name from the words file by key, asks for no name, and lists only the backend's services", () => {
  const win = readFileSync(join(HERE, 'ConnectionsWindow.jsx'), 'utf8')
  assert.doesNotMatch(win, /provider\.label|\.label\s*:\s*item\.provider|\{item\.provider\}/)
  assert.doesNotMatch(win, /<Field|connection-label|ws\.conn\.name/, 'a name field is back')
  assert.doesNotMatch(win, /\['mail'|"mail"|'calendar'|'drive'/, 'the screen keeps its own list of services')
  // what a row says of a service comes from serviceWords (the backend's answer for this person), never drawn by itself
  assert.match(win, /serviceWords\(service, own, owner\)/)
  assert.doesNotMatch(win, /ws\.conn\.(tool|toolAuto|toolSecond|lost)\./, 'an ability drawn outside serviceWords')
  // the tools read every connected account (fix 2), so another account can be added, asking what every row asks
  assert.match(win, /start\(provider\.provider, providerAsks\(provider\)\)/)
  assert.match(win, /canBring \? providerAsks\(provider\) : service\.asks/)          // an own app is asked once, for everything
  // the account's address is personal data, the kit's way
  assert.match(win, /<Data of="person">\{user\}<wbr \/>\{account\.slice\(user\.length\)\}<\/Data>/)
  assert.equal(en['ws.conn.connectedAs'], undefined)
})

test('a provider name comes from the words file by its key', async () => {
  const { default: i18next } = await import('i18next')
  const i = i18next.createInstance()
  await i.init({ lng: 'en', fallbackLng: 'en', keySeparator: false, nsSeparator: false, interpolation: { escapeValue: false },
    resources: { en: { translation: en } } })
  assert.equal(providerName(i.t.bind(i), 'google'), 'Google')
})

test('one row per account of the provider, with the listed services it holds; what no account holds is there to connect', () => {
  const google = { provider: 'google', configured: true, services: [{ key: 'mail', tools: ['search_email'] }, { key: 'calendar', tools: ['get_calendar'] }] }
  const a = { id: 'a', provider: 'google', services: ['mail', 'drafts'], status: 'connected' }
  const b = { id: 'b', provider: 'google', services: ['drive'], status: 'connected' }
  const c = { id: 'c', provider: 'other', services: ['mail'], status: 'connected' }
  const rows = accountRows(google, [a, b, c])
  assert.deepEqual(rows.accounts.map((r) => [r.item.id, r.services.map((s) => s.service.key)]), [['a', ['mail']], ['b', []]], 'an account without a listed service can still be disconnected')
  assert.deepEqual(rows.open.map((s) => s.key), ['calendar'])
  assert.equal(rows.connected, true)
  const none = accountRows(google, [])
  assert.deepEqual([none.accounts, none.open.map((s) => s.key), none.connected], [[], ['mail', 'calendar'], false])
  assert.deepEqual(['mail', 'calendar', 'drive'].map((k) => serviceMark('google', k)), ['gmail', 'googlecalendar', 'google'])
  assert.equal(serviceMark('other', 'mail'), 'other')
})

// S10 - GOOGLE-SCOPES-MERGE: one account, two services, one permission missing. Each service shows its own recorded
// state; the account's row shows the state that needs the person most, so its one button is the one that helps.
test('a service shows the state the backend recorded for it, and the row the one that needs the person most', () => {
  const google = { provider: 'google', services: [{ key: 'mail', reads: ['a'] }, { key: 'calendar', reads: ['a'] }] }
  const one = (mail, calendar, own = 'connected') => ({ id: 'a', provider: 'google', services: ['calendar', 'drafts', 'mail'], status: own, status_reason: null,
    service_states: { mail, calendar } })
  const fine = { status: 'connected', reason: '' }
  const lost = { status: 'needs_reconnect', reason: 'scope_missing' }
  const slow = { status: 'error', reason: 'rate_limited' }
  const [row] = accountRows(google, [one(fine, lost)]).accounts
  assert.deepEqual([row.item.status, row.item.status_reason, offersReconnect(row.item)], ['needs_reconnect', 'scope_missing', true])
  assert.deepEqual(row.services.map((s) => s.item.status), ['connected', 'needs_reconnect'])
  assert.deepEqual(serviceWords(row.services[1].service, row.services[1].item, true), ['ws.conn.lost.scope_missing'])
  // lost access comes before a problem, whichever service has it; a problem before what works
  assert.equal(accountRows(google, [one(slow, lost)]).accounts[0].item.status, 'needs_reconnect')
  const [limited] = accountRows(google, [one(fine, slow)]).accounts
  assert.deepEqual([limited.item.status, offersReconnect(limited.item)], ['error', false])
  assert.deepEqual(serviceWords(limited.services[1].service, limited.services[1].item, true), ['ws.conn.state.error'])
  // every service works: the row says nothing, whatever the account's own last state was
  assert.deepEqual(accountRows(google, [one(fine, fine, 'needs_reconnect')]).accounts[0].item.status, 'connected')
  for (const reason of LOST_ACCESS) assert.ok(en[`ws.conn.lost.${reason}`]?.trim(), reason)
})

// S23 - CONNECTIONS-LIST fix 1: the words never promise more than the tools do for this person and this account
const mail = { key: 'mail', tools: ['search_email', 'read_email', 'draft_message', 'send_email'], serves: 'owner',
  reads: ['a', 'b'], writes: 'a', asks: ['mail', 'drafts'], modes: { send_email: 'ask' } }
const calendar = { key: 'calendar', tools: ['get_calendar', 'get_free_busy', 'add_calendar_block'],
  serves: 'owner', reads: ['a', 'b'], writes: 'a', asks: ['calendar'], modes: { add_calendar_block: 'ask' } }
const words = (service, id) => abilityWords(service, { id }).map((key) => { assert.ok(en[key]?.trim(), key); return en[key] })

test('an account says what is done with it, and no more: not what goes to another account, and nothing where it is not read', () => {
  assert.deepEqual(words(mail, 'a'), ['Search', 'Read', 'Draft replies', 'Send after your yes'])
  assert.deepEqual(words(mail, 'b'), ['Search', 'Read', 'Draft replies', 'Reply after your yes'], 'a new email goes out from the first mailbox only')
  assert.deepEqual(words(calendar, 'a'), ['Read', 'Find free time', 'Add after your yes'])
  assert.deepEqual(words(calendar, 'b'), ['Read', 'Find free time'], 'a new block goes to the first calendar only')
  assert.deepEqual(words({ ...calendar, reads: ['a'] }, 'b'), [])
  assert.deepEqual(serviceWords({ ...calendar, reads: ['a'] }, { id: 'b', status: 'connected' }, true), ['ws.conn.notRead'])
  assert.deepEqual(providerAsks({ services: [mail, calendar] }), ['mail', 'drafts', 'calendar'])
})

test("an acting tool's word follows the business's setting (L7): asked first, by itself, or not there", () => {
  const under = (mode) => words({ ...calendar, modes: { add_calendar_block: mode } }, 'a').slice(2)
  assert.deepEqual([under('ask'), under('auto'), under('off')], [['Add after your yes'], ['Add without asking'], []])
  assert.deepEqual(words({ ...mail, modes: { send_email: 'auto' } }, 'a').slice(3), ['Send after your yes'], 'sending is never automatic')
  assert.deepEqual(words({ ...mail, modes: { send_email: 'off' } }, 'b').slice(3), [])
})

test('a service whose tools read only for the owners says so to whoever is not one', () => {
  assert.deepEqual(serviceWords(mail, { id: 'a', status: 'connected' }, false), ['ws.conn.ownersAsk'])
  assert.equal(serviceWords(mail, { id: 'a', status: 'connected' }, true).length, 4)
  assert.equal(serviceWords({ ...mail, serves: 'everyone' }, { id: 'a', status: 'connected' }, false).length, 4)
})

test('whoever may not see which accounts are connected gets one fixed line, the same whether or not one exists (S18.315 H2)', () => {
  const win = readFileSync(join(HERE, 'ConnectionsWindow.jsx'), 'utf8')
  assert.match(win, /view\.reason === 'owner_only'/)
  assert.match(win, /\{hidden \? <div data-line="ws\.conn\.ownerOnly"><Note>\{t\('ws\.conn\.ownerOnly'\)\}<\/Note><\/div>/)
  assert.equal(en['ws.conn.ownerOnly'], 'Only an owner sees which accounts are connected.')
  assert.ok(WAITING_FOR_THE_LANGUAGE_SYSTEM.includes('ws.conn.ownerOnly'))
})
