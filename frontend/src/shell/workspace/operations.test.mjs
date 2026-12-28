// Background work and Usage and spending in the shell (features 1.4 and 2.3, S11's routes; rebuilt as kit windows
// in S14 round 5): every call goes through the shell's backend client (the signed-in person and the open business,
// never a token of their own), the windows are kit parts with Back and X, nothing the person sets is typed, a
// failed call is said in the person's language (never the server's words), every schedule the backend runs has
// its name in English, historic labels retain Hebrew, and one cost format serves every AI amount.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { capChoices, CAPS, createOperationsClient, halfHours } from './operationsClient.js'
import { refusalOf } from '../backend/refusal.js'
import { formatCost, resetLocale, setLocaleSettings, setPersonLanguage, zoneLabel } from '../../lib/format.js'
import { WAITING_FOR_THE_LANGUAGE_SYSTEM } from '../i18n/englishOnly.js'

const HERE = dirname(fileURLToPath(import.meta.url))
const LOCALES = join(HERE, '..', 'i18n', 'locales')
const en = JSON.parse(readFileSync(join(LOCALES, 'en.json'), 'utf8'))
const he = JSON.parse(readFileSync(join(LOCALES, 'he.json'), 'utf8'))
const holes = (s) => (String(s).match(/\{\{?\w+\}?\}/g) || []).sort().join()

function fakeBackend(answers = {}) {
  const calls = []
  return {
    calls,
    async request(path, init = {}) {
      calls.push({ path, method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : null })
      const key = `${init.method || 'GET'} ${path.split('?')[0]}`
      const [status, body] = answers[key] || [200, {}]
      return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
    },
  }
}

test('every call goes through the shell backend client to S11 routes', async () => {
  const backend = fakeBackend()
  const c = createOperationsClient({ backend })
  assert.equal(c.jobs, undefined, 'the work is the one read of work: hud/work/workClient.js (S18 - REGISTRY-SLICE-2)')
  assert.equal(c.retry, undefined)
  assert.equal(c.receipt, undefined)
  await c.schedules()
  await c.settings()
  await c.saveSettings({ quiet_enabled: true, quiet_start: '21:00', quiet_end: '07:30' })
  await c.held()
  await c.usage()
  await c.charges({ offset: 20 })
  await c.saveCap(250)
  assert.deepEqual(backend.calls.map((x) => `${x.method} ${x.path}`), [
    'GET /background/schedules',
    'GET /background/settings', 'PUT /background/settings', 'GET /background/outbox?offset=0&limit=20', 'GET /usage',
    'GET /usage/ledger?offset=20&limit=20', 'PUT /usage/cap'])
  assert.deepEqual(backend.calls[2].body, { quiet_enabled: true, quiet_start: '21:00', quiet_end: '07:30' })
  assert.deepEqual(backend.calls[6].body, { monthly_cap_usd: 250 })
})

test("a failed call is said in the person's words, never the server's", async () => {
  const backend = fakeBackend({ 'GET /usage': [401, { detail: 'Sign in first (Authorization: Bearer <token>)' }],
    'PUT /usage/cap': [403, { code: 'role_required', detail: 'role_required' }] })
  const c = createOperationsClient({ backend })
  const t = (k) => `T:${k}`
  const load = await c.usage().catch((e) => e)
  assert.equal(load.status, 401)
  assert.equal(refusalOf(t, load, 'ws.ops.loadFailed', { codes: { role_required: 'ws.ops.notAllowed' } }).text, 'T:ws.ops.loadFailed')
  const save = await c.saveCap(10).catch((e) => e)
  assert.equal(refusalOf(t, save, 'ws.ops.saveFailed', { codes: { role_required: 'ws.ops.notAllowed' } }).text, 'T:ws.ops.notAllowed')
  assert.doesNotMatch(load.message, /Bearer|Sign in/)
})

test('quiet hours and the cap are chosen from lists', () => {
  const times = halfHours()
  assert.equal(times.length, 48)
  assert.equal(times[0], '00:00')
  assert.equal(times[47], '23:30')
  assert.deepEqual(capChoices(150), CAPS)
  assert.ok(capChoices(1).includes(1))
  assert.deepEqual(capChoices(0), CAPS)
})

test('the windows are kit windows with Back and X, on the shell backend, with no typed setting', () => {
  for (const name of ['BackgroundWindow.jsx', 'UsageWindow.jsx']) {
    const src = readFileSync(join(HERE, name), 'utf8')
    assert.match(src, /<Window [^>]*onBack=\{(?:onBack|back)\} onClose=\{onClose\}/, name)
    assert.match(src, /useWorkspace\(\)/, name)
    assert.doesNotMatch(src, /lib\/api|operationsApi|supabase|Authorization|<Field|type="(number|time)"|style=\{|className=/, name)
    assert.doesNotMatch(src, /\.message\b/, `${name} shows no server words`)
  }
  const period = readFileSync(join(HERE, 'UsagePeriod.jsx'), 'utf8')
  const dateFields = /<Field label=\{t\('ws\.use\.(start|end)'\)\}[^\n]*?\/>/g
  assert.deepEqual([...period.matchAll(dateFields)].map((field) => field[1]), ['start', 'end'])
  assert.doesNotMatch(period.replace(dateFields, ''), /<Field|<(?:input|textarea)\b|contentEditable/)
})

test('the Background window explains a usage accounting failure', () => {
  const src = readFileSync(join(HERE, 'BackgroundWindow.jsx'), 'utf8')
  assert.match(src, /<WorkItems fold onOpenChat=\{onOpenChat\} \/>/)
  const rows = readFileSync(join(HERE, '../../hud/work/WorkItems.jsx'), 'utf8')
  const line = readFileSync(join(HERE, '../../hud/chat2/actionText.js'), 'utf8')
  assert.match(line, /failure: row\.readable && row\.failure_code === 'usage_unavailable' \? row\.failure_code : null/)
  assert.match(rows, /line\.failure \? <Hint>\{t\(`work\.failure\.\$\{line\.failure\}`\)\}/)
  assert.equal(en['work.failure.usage_unavailable'],
    'This job stopped waiting for usage accounting. Try it again when service is restored.')
})

test("a member's usage window shows only their own figures and of the cap only whether it is reached", () => {
  const src = readFileSync(join(HERE, 'UsageWindow.jsx'), 'utf8')
  assert.match(src, /const mine = usage\?\.scope === 'member'/)
  assert.match(src, /const reached = month\?\.cap_reached === true/)
  assert.match(src, /const near = !mine && /)
  assert.match(src, /mine \? 'ws\.use\.spentMineLabel' : 'ws\.use\.spentLabel'/)
  assert.match(src, /!mine \? <KeyValue label=\{t\('ws\.use\.month'\)\}/)
  assert.match(src, /spent: total\(monthSpent, currency\), cap: total\(cap, currency\)/)
  assert.ok(en['ws.use.spentMineLabel'])
})

test('the request log is the one ledger read: a member is given only the charges they may read, and an empty period says so', () => {
  // the read rule of the ledger (usage_ledger_read_by_cause) limits a member to their own charges; the screen draws what it is given
  const log = readFileSync(join(HERE, 'RequestLog.jsx'), 'utf8')
  assert.match(log, /client\.charges\(\{ offset, period \}\)/)
  assert.match(log, /t\('ws\.use\.emptyPeriod'\)/)
  assert.doesNotMatch(log, /setMine|ws\.mine\.requestsEmpty|\/ai\/requests/)
  assert.ok(en['ws.use.emptyPeriod'])
})

// New schedule labels wait for the language system before receiving a Hebrew translation.
const historicSchedules = [
  'recovery_expiry',
  'flow_scheduler',
  'morning_round',
  'agent_cycles',
  'agent_wakes',
  'task_executor',
  'on_this_day',
  'daily_story',
  'learning_stories',
  'dev_log_sync',
  'social_learn',
  'autonomous_runner',
  'inbox_triage',
  'inbox_maintenance',
  'task_reminders',
  'social_metrics',
  'sentinel',
  'weekly_review',
  'gap_sweep',
  'expense_import',
  'website_email_replies',
  'chat_memory',
  'agent_events',
  'completion_delivery',
  'ai_model_lists',
  'connection_health',
  'outbox_release',
  'agent_followup',
]

test('every word of the two windows is in Hebrew, with the same placeholders', () => {
  // (keys waiting for the language system are English only, owner's rule of 13 Nov: englishOnly.js)
  const mine = Object.keys(en).filter((k) => (/^ws\.(bg|ops|use)\./.test(k) || k === 'ws.biz.background' || k === 'ws.biz.usage')
    && !WAITING_FOR_THE_LANGUAGE_SYSTEM.includes(k)
    && (!k.startsWith('ws.bg.schedule.') || historicSchedules.includes(k.slice('ws.bg.schedule.'.length))))
  assert.ok(mine.length >= 100, String(mine.length))
  const base = (k) => k.replace(/_(one|other)$/, '')
  const missing = mine.filter((k) => !he[k] && !he[`${base(k)}_other`])
  assert.deepEqual(missing, [])
  assert.deepEqual(mine.filter((k) => he[k] && /[A-Za-z]{3}/.test(String(en[k]).replace(/\{\{\w+\}\}/g, '')) && !/[֐-׿]/.test(he[k])), [])
  assert.deepEqual(mine.filter((k) => he[k] && holes(he[k]) !== holes(en[k])), [])
})

test('schedule names are available in English and historic names retain Hebrew', () => {
  const src = readFileSync(join(HERE, '..', '..', '..', '..', 'backend', 'services', 'background', 'schedules.py'), 'utf8')
  const keys = [...src.matchAll(/Schedule\(\s*'(\w+)'/g)].map((m) => m[1])
  assert.ok(keys.length >= 5, String(keys.length))
  assert.deepEqual(keys.filter((k) => !en[`ws.bg.schedule.${k}`]), [])
  assert.deepEqual(historicSchedules.filter((k) => !he[`ws.bg.schedule.${k}`]), [])
})

test('one cost format: cents, two digits under a cent, words under a hundredth of a cent, the language decides the sign', () => {
  resetLocale()
  setLocaleSettings({ timezone: 'UTC', currency: 'USD', language: 'en' })
  assert.equal(formatCost(12.5, 'USD'), '$12.50')
  assert.equal(formatCost(0.0056, 'USD'), '$0.0056')
  assert.equal(formatCost(0.00563, 'USD'), '$0.0056')
  assert.equal(formatCost(0.0123, 'USD'), '$0.01')
  assert.equal(formatCost(0, 'USD'), '$0.00')
  assert.equal(formatCost(0.00001, 'USD', { under: (a) => `under ${a}` }), 'under $0.0001')
  setPersonLanguage('he')
  const hebrew = formatCost(0.0056, 'USD')
  assert.match(hebrew, /0\.0056/)
  assert.match(hebrew, /\$/)
  assert.equal(hebrew, new Intl.NumberFormat('he', { style: 'currency', currency: 'USD', maximumSignificantDigits: 2 }).format(0.0056))
  resetLocale()
})

test("Usage names what caused a charge in words, never the meter's keys (round 6)", async () => {
  const { featureKey, FEATURES } = await import('./operationsClient.js')
  assert.equal(featureKey('request:POST /brain/v2/chats/x/requests'), 'chat')
  assert.equal(featureKey('router:writing'), 'writing')
  // the new brain's chat turn and its answer check are the chat; its picture reading is vision
  assert.equal(featureKey('agent_turn'), 'chat')
  assert.equal(featureKey('agent_reply_check'), 'chat')
  assert.equal(featureKey('agent_read_image'), 'vision')
  assert.equal(featureKey('agent report'), 'agent_report')
  assert.equal(featureKey('platform:ai_model_lists'), 'platform')
  assert.equal(featureKey('something new'), 'other')
  for (const key of FEATURES) {
    assert.ok(en[`ws.use.feature.${key}`], key)
    assert.ok(/[֐-׿]/.test(he[`ws.use.feature.${key}`]), key)
  }
  const { modelName } = await import('./modelsClient.js')
  assert.equal(modelName('claude-haiku-5-5'), 'Claude Haiku 5.5')
})

test('the business clock names its zone in the reader\'s language', () => {
  resetLocale()
  setLocaleSettings({ timezone: 'America/New_York', currency: 'USD', language: 'en' })
  assert.equal(zoneLabel(), 'New York time')
  setPersonLanguage('he')
  assert.match(zoneLabel(), /[֐-׿]/)
  assert.doesNotMatch(zoneLabel(), /New York/)
  resetLocale()
})

test('By feature shows each name once, its calls and cost added up (round 7)', async () => {
  const { featureTotals } = await import('./operationsClient.js')
  const got = featureTotals([{ feature: 'request:POST /brain/v2/chats/x/requests', calls: 1, cost_usd: 0.04 },
    { feature: 'router:chat', calls: 2, cost_usd: 0.0056 }, { feature: 'research', calls: 1, cost_usd: 12.5 }])
  assert.deepEqual(got.map((f) => f.key), ['research', 'chat'])
  assert.equal(got[1].calls, 3)
  assert.ok(Math.abs(got[1].cost_usd - 0.0456) < 1e-9)
})

test('usage requests keep the selected period across totals and charge pages', async () => {
  const backend = fakeBackend()
  const client = createOperationsClient({ backend })
  const period = { period: 'custom', start: '2024-02-29', end: '2024-03-01' }
  await client.usage(period)
  await client.allUsage(period)
  await client.charges({ offset: 20, period })
  assert.deepEqual(backend.calls.map(({ path }) => path), [
    '/usage/period?period=custom&start=2024-02-29&end=2024-03-01',
    '/usage/all?period=custom&start=2024-02-29&end=2024-03-01',
    '/usage/ledger?offset=20&limit=20&period=custom&start=2024-02-29&end=2024-03-01',
  ])
})
