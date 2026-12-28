// The model screens in the shell: every request goes through the shell's backend
// client (it names the person and the open business); both model screens read one view (GET /models, built by the
// backend's services/ai/model_view.py: frontend/test-fixtures/model-views.json is that build, held equal to it by
// backend/tests/test_model_view.py) and write only through /models; they word the backend's warning codes and figures
// and never decide a model or a warning themselves.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createModelsClient } from './modelsClient.js'
import { choosable, costText, fallbackLabel, quickSections, speedText,
  warningLines, whyText } from './modelChoice.js'

const FIX = JSON.parse(readFileSync(new URL('../../../test-fixtures/model-views.json', import.meta.url), 'utf8'))
const EN = JSON.parse(readFileSync(new URL('../i18n/locales/en.json', import.meta.url), 'utf8'))
const t = (k, o = {}) => String(EN[k] ?? k).replace(/{{(\w+)}}/g, (_, n) => (o[n] ?? ''))
const { sonnet: SONNET, haiku: HAIKU, opus: OPUS } = FIX.models

function fakeBackend(answers = {}) {
  const calls = []
  return {
    calls,
    async request(path, init = {}) {
      calls.push({ path, method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : null })
      const [status, body] = answers[`${init.method || 'GET'} ${path.split('?')[0]}`] || [200, { ok: true }]
      return { ok: status < 400, status, json: async () => body }
    }
  }
}

test('every model request goes through the backend client, with the right method and body', async () => {
  const backend = fakeBackend()
  const c = createModelsClient({ backend })
  await c.models()
  await c.refresh()
  await c.view()
  await c.view('chat 1')
  await c.pick('chat', 'conversation', HAIKU, 'chat 1')
  await c.unpick('chat', 'conversation', 'chat 1')
  await c.pick('person', 'conversation', HAIKU)
  await c.unpick('person', 'jobs')
  await c.pick('business', 'conversation', SONNET)
  await c.unpick('business', 'conversation')
  assert.deepEqual(backend.calls.map((x) => `${x.method} ${x.path}`), [
    'GET /ai/models', 'POST /ai/models/refresh', 'GET /models', 'GET /models?chat=chat%201',
    'PUT /models/chats/chat%201/conversation', 'DELETE /models/chats/chat%201/conversation', 'PUT /models/mine/conversation',
    'DELETE /models/mine/jobs', 'PUT /models/business/conversation', 'DELETE /models/business/conversation'])
  assert.deepEqual(backend.calls[4].body, { model: HAIKU })
})

test('one path: the old controls are gone from the client (chat mode, job types, Try it, the pool)', () => {
  const c = createModelsClient({ backend: fakeBackend() })
  for (const gone of ['chatMode', 'choose', 'reset', 'seen', 'run', 'pool', 'policy']) assert.equal(c[gone], undefined, gone)
  const src = readFileSync(new URL('./modelsClient.js', import.meta.url), 'utf8')
  for (const path of ['/ai/chat-mode', '/ai/job-types', '/ai/run', '/ai/router/pool', '/ai/router/policy']) assert.ok(!src.includes(path), path)
})

test("the quick select reads the one view and saves through one chat endpoint", () => {
  const quick = readFileSync(new URL('../../hud/chat2/QuickSelect.jsx', import.meta.url), 'utf8')
  const calls = [...quick.matchAll(/client\.(\w+)\(/g)].map((m) => m[1])
  // S10 - MODEL-SELECTOR-M5: it also closes the mover's notices it shows (closeMoved), never another level's setting
  assert.deepEqual([...new Set(calls)].sort(), ['closeMoved', 'pick', 'unpick', 'view'])
  const writes = [...quick.matchAll(/client\.(?:pick|unpick)\('(\w+)'/g)].map((m) => m[1])
  assert.deepEqual(writes, ['chat', 'chat', 'person', 'chat'], 'the one other level: a model kept for jobs goes when the own model does them')
})

test('the quick menu distinguishes an older chat from a pick already saved for future chats', () => {
  const view = structuredClone(FIX.owner)
  const reply = view.kinds.find(k => k.kind === 'conversation')
  reply.values.chat = SONNET
  reply.values.person = HAIKU
  assert.equal(quickSections(view)[0].own, true)
  reply.values.person = SONNET
  assert.equal(quickSections(view)[0].own, false)
  assert.equal(quickSections(view)[0].personal, SONNET)
})

test('a refused pick throws with the code and the models that can be chosen', async () => {
  const backend = fakeBackend({ 'PUT /models/mine/conversation': [409, { code: 'not_allowed', models: [SONNET] }] })
  await assert.rejects(createModelsClient({ backend }).pick('person', 'conversation', OPUS),
    (e) => e.code === 'not_allowed' && e.status === 409 && e.details.models[0] === SONNET)
})

// ------------------------------------------------------------------ the words of the view (design 6.3 and 7)

test('line 6: the quick select offers the models of the kind the person may choose, measured or not', () => {
  const [replies, ...rest] = quickSections(FIX.owner)
  assert.equal(replies.kind, 'conversation')
  assert.deepEqual(replies.models, [SONNET, HAIKU, 'claude-sonnet-5-6'], 'a light model nobody measured stands there too, with its warning')
  // jobs (heavy, Kalmex's rated pick ready since M3); search has no quick class: full menu only
  assert.deepEqual(rest.map((x) => [x.kind, x.models[0]]), [['jobs', OPUS]])
  assert.deepEqual(quickSections(FIX.measured)[0].models, [SONNET, HAIKU, 'claude-sonnet-5-6'], 'once measured, Haiku joins; heavy Opus never')
  assert.deepEqual(quickSections(FIX.member), [], 'a member without a chat of their own: no chat pick')
})

test('line 9: a member may choose only what the owner allows; owners and admins choose for the business', () => {
  assert.deepEqual(choosable(FIX.member, 'conversation', 'person'), [SONNET])
  assert.deepEqual(choosable(FIX.member, 'conversation', 'business'), [])
  assert.equal(whyText(t, FIX.member, 'conversation', OPUS, 'person'), 'Not allowed for you')
  assert.ok(choosable(FIX.owner, 'conversation', 'business').includes(OPUS))
  assert.ok(choosable(FIX.owner, 'jobs', 'person').includes(OPUS), 'jobs: read by the work since M3, so a control')
  assert.deepEqual(choosable(FIX.member, 'jobs', 'person'), [OPUS], 'a member: only what the business gives')
})

test('line 7: Opus on replies says it is made for long work and twice the cost, with the figures of the backend', () => {
  const lines = warningLines(t, FIX.measured, 'conversation', OPUS, 'person').map((w) => w.text)
  assert.equal(lines[0], 'Made for long work, not quick replies.')
  const row = FIX.measured.kinds[0].rows[OPUS].warnings.person.find((w) => w.code === 'dearer')
  assert.equal(row.ratio, 2)
  assert.match(lines[1], /^About 2 times the cost: about \$0\.\d+ a reply instead of \$0\.\d+\.$/)
  assert.match(lines.join(' '), /About 1\.6 times slower to start a reply than Claude Sonnet 5\.5\./)
  // before R-M1 (the real catalogue): no cost figure is made up, and an unknown speed stays blank
  const real = warningLines(t, FIX.owner, 'conversation', OPUS, 'person').map((w) => w.text)
  assert.deepEqual(real.slice(0, 2), ['Made for long work, not quick replies.',
    'Kalmex has not tested this model for replies yet. Replies may fail more often.'])
  assert.equal(speedText(t, FIX.owner, 'conversation', OPUS), '')
  assert.equal(speedText(t, FIX.owner, 'conversation', SONNET), '1.4 s to start')
  assert.equal(costText(t, FIX.owner, 'conversation', OPUS), '$4.00 in, $20.00 out per million tokens')
  assert.match(costText(t, FIX.owner, 'jobs', OPUS), /^about \$0\.\d+ a job$/)
})

test('the model window omits unavailable kinds and unknown figures', async () => {
  const { windowKinds, contextText } = await import('./modelChoice.js')
  const kinds = [{ kind: 'conversation', honoured: true, levels: ['person'] },
    { kind: 'jobs', honoured: false, levels: ['person'] }, { kind: 'images', honoured: true, levels: [] }]
  assert.deepEqual(windowKinds({ kinds }), [kinds[0]])
  assert.equal(contextText(t, {}), '')
})

test('line 8: a switch in a warm chat asks first only when it costs an amount that matters, worded as a cost', () => {
  const w = warningLines(t, FIX.owner, 'conversation', OPUS, 'chat').find((x) => x.code === 'switch_cache')
  assert.ok(w, 'warm chat of 15,400 tokens')
  assert.equal(warningLines(t, FIX.owner, 'conversation', HAIKU, 'chat').find((x) => x.code === 'switch_cache'), undefined,
    'moving to a much cheaper model costs under half a cent: no question')
  assert.equal(warningLines(t, FIX.measured, 'conversation', SONNET, 'chat').find((x) => x.code === 'switch_cache'), undefined,
    'about four cents: no question')
  assert.match(w.text, /^Switching costs about \$0\.\d+ more, once: the new model reads this chat from the start\./)
  assert.equal(warningLines(t, FIX.owner, 'conversation', OPUS, 'person').find((x) => x.code === 'switch_cache'), undefined,
    'a default is not a switch of this chat')
})

test('catalogue includes unconnected providers without offering them as defaults', () => {
  assert.deepEqual(new Set(FIX.owner.models.map(m => m.provider)), new Set(['anthropic', 'openai', 'google']))
  assert.ok(choosable(FIX.owner, 'conversation', 'person').every(id => id.startsWith('claude-')))
  assert.deepEqual(FIX.owner.kinds.map((k) => k.kind), FIX.kinds)
})

test('provider folds use the effective catalogue prices, keep unknown models unpriced and sort older releases', async () => {
  const { providerRows } = await import('./modelChoice.js')
  const empty = providerRows(FIX.empty, [], 'anthropic')
  assert.deepEqual(empty.current.map(m => m.id), [HAIKU, 'claude-sonnet-5-6', SONNET, 'claude-opus-5-6', OPUS, 'claude-fable-5-2'])
  assert.equal(empty.older.length, 10)
  const live = [{ id: SONNET, state: 'retired', prices: { input: 999 }, provider: 'anthropic' },
    { id: 'future', provider: 'anthropic', state: 'new', prices: { input: 999 } }]
  const { current, older } = providerRows(FIX.owner, live, 'anthropic', SONNET)
  assert.equal(current.find(m => m.id === 'future').prices, undefined)
  assert.equal(older.find(m => m.id === SONNET).prices.input, 2)
  assert.ok(older.find(m => m.id === SONNET).retired)
  assert.ok(older.findIndex(m => m.id === 'claude-opus-4-8') < older.findIndex(m => m.id === 'claude-opus-4-5'))
})

test('every word the model screens use is in the language pack, with no long dash', () => {
  const sources = ['./modelChoice.js', './ModelsWindow.jsx', './ModelFold.jsx', '../../hud/chat2/QuickSelect.jsx']
    .map((p) => readFileSync(new URL(p, import.meta.url), 'utf8')).join('\n')
  const keys = [...sources.matchAll(/'(models\.[\w.]+)'/g)].map((m) => m[1])
  assert.ok(keys.length > 40)
  assert.deepEqual(keys.filter((k) => !(k in EN)), [])
  const long = new RegExp('[' + String.fromCharCode(0x2013, 0x2014) + ']')
  assert.deepEqual(Object.entries(EN).filter(([k, v]) => k.startsWith('models.') && long.test(v)), [])
})

// S118 LOCAL-MODEL-BASIC: the Local model block goes through the same backend client; the model on this computer is
// offered for chat and writing only, never for research or vision, and never in the providers' own lists.
test('the local model block: detect, save, test through the backend client', async () => {
  const backend = fakeBackend({
    'GET /ai/local': [200, { self_hosted: true, default_address: 'http://127.0.0.1:11434/v1', address: '', model: '' }],
    'POST /ai/local/detect': [200, { state: 'found', runtime: 'Ollama', models: [], other: [], count: 0 }],
    'PUT /ai/local': [200, { address: 'http://127.0.0.1:11434/v1', model: 'local:qwen3:8b' }],
    'POST /ai/local/test': [409, { code: 'not_self_hosted', detail: 'refused' }]
  })
  const c = createModelsClient({ backend })
  assert.equal((await c.local()).default_address, 'http://127.0.0.1:11434/v1')
  assert.equal((await c.localDetect('http://127.0.0.1:11434/v1')).state, 'found')
  assert.equal((await c.localSave('http://127.0.0.1:11434/v1', 'local:qwen3:8b')).model, 'local:qwen3:8b')
  const tested = await c.localTest()
  assert.deepEqual([tested.ok, tested.error.code], [false, 'not_self_hosted'])
  assert.deepEqual(backend.calls.map((x) => `${x.method} ${x.path}`), [
    'GET /ai/local', 'POST /ai/local/detect', 'PUT /ai/local', 'POST /ai/local/test'])
  assert.deepEqual(backend.calls[2].body, { address: 'http://127.0.0.1:11434/v1', model: 'local:qwen3:8b' })
  assert.deepEqual(backend.calls[3].body, {})          // Test runs only the caller's own saved model (owner rule 4)
})

test('the model on this computer is never a choice of the one setting before Kalmex checked it there', () => {
  // local models design step 2 (the format check on the person's computer) is not built: no local model is offered
  for (const v of [FIX.owner, FIX.member, FIX.measured]) {
    assert.ok(v.models.every((m) => !String(m.id).startsWith('local:')))
    assert.ok(v.kinds.every((k) => Object.keys(k.rows).every((m) => !m.startsWith('local:'))))
  }
})

// S118 round 3: the block only for owners and admins (the first layer; the backend refuses a member too), and a
// failed Test says its real cause in one plain line from the catalog.
test('the Local model block is shown to owners and admins only', async () => {
  const { showsLocalBlock } = await import('./modelsClient.js')
  assert.equal(showsLocalBlock({ can_change: true }), true)
  for (const view of [{ can_change: false }, {}, null, { can_change: 'yes' }, { local_saved: 'yes' }]) assert.equal(showsLocalBlock(view), false)
  // round 4: a demoted person who still has their own row sees the block (to read that it serves nothing, and remove it)
  assert.equal(showsLocalBlock({ can_change: false, local_saved: true }), true)
})

// CHECK-S1 High 2: Test turned an uncoded rejection into local_failed and chose its line with a selector of its own,
// whose fallback had no next step. A failed Test is now chosen by the shared selection only, for every transport.
test('a failed Test names its cause through the shared selection, for every way a request can fail', async () => {
  const { testRefusal } = await import('./modelsClient.js')
  const { isRefusal } = await import('../backend/refusal.js')
  const { readFileSync } = await import('node:fs')
  const en = JSON.parse(readFileSync(new URL('../i18n/locales/en.json', import.meta.url), 'utf8'))
  const keys = JSON.parse(readFileSync(new URL('../backend/refusalKeys.json', import.meta.url), 'utf8'))
  const t = (key) => en[key]
  const raw = 'raw-server-words@example.test'
  const said = (error) => { const r = testRefusal(t, error); assert.ok(isRefusal(r)); assert.doesNotMatch(r.text, /raw-server-words/); return r.key }
  assert.equal(said({ status: 503, code: 'ledger_unavailable', detail: raw }), keys.ledger_unavailable)
  assert.equal(said({ status: 409, code: 'not_set_up', detail: raw }), keys.not_set_up)
  assert.equal(said({ status: 502, code: 'local_failed', detail: raw }), keys.local_failed)
  for (const code of ['metadata', 'private', 'link_local']) assert.equal(said({ status: 409, code }), 'ws.ai.local.testFailed.address', code)
  for (const error of [{ status: 500, detail: raw }, { status: 0 }, { status: 500 }, { status: 502, code: 'something_new' }, null]) {
    assert.equal(said(error), 'ws.ai.local.testFailed.answer')
  }
  // the line drawn when the model did not answer says what to do next
  assert.match(en['ws.ai.local.testFailed.answer'], /\. (Check|Try|Press)/)
  assert.match(en[keys.local_failed], /\. (Check|Try|Press)/)
  // the block has no selector of its own: its failed Test is the shared selection's value, drawn by the refusal part
  const block = readFileSync(new URL('./LocalModelBlock.jsx', import.meta.url), 'utf8')
  assert.match(block, /refused: testRefusal\(t, err\)/)
  assert.match(block, /<Refusal value=\{failed\.refused\} data-local-test="failed"/)
  assert.doesNotMatch(block, /testFailed\.|'local_failed'/)
})

test('the local key and Remove go through the backend client; the key is sent once and never read back', async () => {
  const backend = fakeBackend({
    'PUT /ai/local/key': [200, { key_set: true }], 'DELETE /ai/local/key': [200, { key_set: false }],
    'DELETE /ai/local': [200, { saved: false }]
  })
  const c = createModelsClient({ backend })
  assert.equal((await c.localKeySave('secret-value')).key_set, true)
  assert.equal((await c.localKeyRemove()).key_set, false)
  assert.equal((await c.localRemove()).saved, false)
  assert.deepEqual(backend.calls.map((x) => `${x.method} ${x.path}`), ['PUT /ai/local/key', 'DELETE /ai/local/key', 'DELETE /ai/local'])
  assert.deepEqual(backend.calls[0].body, { key: 'secret-value' })
})

// ------------------------------------------------------------------ S10 - MODEL-SELECTOR-M4-FIX

test('M-1: "Your default" with none set names what would run: the business default when set', () => {
  assert.equal(fallbackLabel(t, FIX.business, 'conversation', 'person'), 'The business default (Claude Haiku 5.5)')
  assert.equal(fallbackLabel(t, FIX.business, 'conversation', 'business'), "Kalmex's recommendation (Claude Sonnet 5.5)")
  assert.equal(fallbackLabel(t, FIX.owner, 'conversation', 'person'), "Kalmex's recommendation (Claude Sonnet 5.5)",
    'no business default: the recommendation runs')
  assert.equal(fallbackLabel(t, FIX.member_business, 'conversation', 'person'), 'The business default (Claude Haiku 5.5)',
    'a member under the starting rule')
  assert.deepEqual(choosable(FIX.member_business, 'conversation', 'person'), [HAIKU])
  const win = readFileSync(new URL('./ModelsWindow.jsx', import.meta.url), 'utf8')
  assert.match(win, /modelOptions\(view, kind, 'person', fallbackLabel\(t, view, kind, 'person'\)\)/)
  assert.ok(!win.includes("t('models.menu.kalmexPick'"), 'the window never assumes the fallback')
})

test('model comparisons and per-million prices keep the precision of each rate', () => {
  const view = structuredClone(FIX.measured)
  const warning = view.kinds.find((k) => k.kind === 'conversation').rows[OPUS].warnings.person
    .find((w) => w.code === 'dearer')
  Object.assign(warning, { cost: 0.015, ref_cost: 0.000015 })
  const line = warningLines(t, view, 'conversation', OPUS, 'person').find((w) => w.code === 'dearer').text
  assert.deepEqual(line.match(/\$\d+\.\d+/g), ['$0.015', '$0.000015'])
  const model = view.models.find((r) => r.id === OPUS)
  model.cost = {}
  model.prices = { input: 0.125, output: 15 }
  assert.equal(costText(t, view, 'conversation', OPUS), '$0.125 in, $15.00 out per million tokens')
})

test('L-5: Use my default in a warm chat asks first, like a pick', () => {
  const quick = readFileSync(new URL('../../hud/chat2/QuickSelect.jsx', import.meta.url), 'utf8')
  assert.match(quick, /function useDefault\(\)[\s\S]*switch_cache[\s\S]*reset: true/)
  assert.match(quick, /data-testid="chat-model-default">|onClick=\{busy \? undefined : useDefault\}/)
})

test('L-2: the phone chat gives its quick select "AI models"', () => {
  const phone = readFileSync(new URL('./PhoneChat.jsx', import.meta.url), 'utf8')
  const screen = phone.slice(phone.indexOf('<ChatScreen phone'), phone.indexOf('/>', phone.indexOf('<ChatScreen phone')))
  assert.ok(screen.includes("onModels={() => open('models')}"), screen)
})

// S118 LOCAL-MODEL-CHECK: the check and the two switches of the Local model block.
test('the check and the switches go through the backend client with the right method and body', async () => {
  const backend = fakeBackend({ 'POST /ai/local/check': [200, { check: { state: 'running', n: 3, total: 30 } }],
    'DELETE /ai/local/check': [200, { check: { state: 'stopped' } }], 'PUT /ai/local/switch': [200, { chat_on: true }] })
  const c = createModelsClient({ backend })
  assert.equal((await c.localCheckStart()).check.n, 3)
  assert.equal((await c.localCheckStop()).check.state, 'stopped')
  assert.equal((await c.localSwitch({ chat_on: true })).chat_on, true)
  assert.deepEqual(backend.calls.map((x) => `${x.method} ${x.path}`), ['POST /ai/local/check', 'DELETE /ai/local/check', 'PUT /ai/local/switch'])
  assert.deepEqual(backend.calls[2].body, { chat_on: true })
})

test('the check result is said in plain words, counts included, with no dash and no zone', async () => {
  const { checkLines, caseLine } = await import('./modelsClient.js')
  const tt = (k, o = {}) => {
    const key = o.count !== undefined ? `${k}_${o.count === 1 ? 'one' : 'other'}` : k
    return String(EN[key] ?? key).replace(/{{(\w+)}}/g, (_, n) => (o[n] ?? ''))
  }
  assert.deepEqual(checkLines(tt, { passed: true, labelled: 30, total: 30 }), ['Passed 30 of 30'])
  const bad = checkLines(tt, { passed: false, labelled: 19, total: 30, counts: { wrong_action: 8, unusable: 1 }, failed_rules: ['labelled', 'speed'], median_first_word: 14 })
  assert.equal(bad[0], 'Not good enough for chat: 19 of 30.')
  assert.ok(bad.includes('It chose the wrong action 8 times.') && bad.includes('1 reply could not be used.'))
  assert.match(bad.at(-1), /too slow/)
  assert.equal(caseLine(tt, { id: 'work-1', expected: 'delegate', got: 'answer' }), 'work-1: wanted background work, got a plain answer')
  for (const [k, v] of Object.entries(EN)) {
    if (k.startsWith('ws.ai.local.check.') || k.startsWith('ws.ai.local.chat') || k === 'ws.ai.local.cloudFallback') {
      assert.doesNotMatch(v, /[\u2013\u2014]|UTC|time zone/i, k)
    }
  }
  // what Everything can not do without a cloud key is said where it matters, on the main screen
  assert.match(EN['hud.ai.line.localOnly'], /Web search and pictures still need an AI key/)
})

test('E6: the switch has no lock, the first press below the minimum warns once (below the measured bar), and the cloud fallback box is off by default', async () => {
  const { readFileSync } = await import('node:fs')
  const block = readFileSync(new URL('./LocalModelBlock.jsx', import.meta.url), 'utf8')
  assert.doesNotMatch(block, /passedNow|check\.lock|lockedWhy|chatOnLocked/)
  assert.match(block, /disabled=\{!!busy \|\| !state\.self_hosted\}/)
  assert.match(block, /if \(below && !warned && !warning\) \{ setWarning\(true\); return \}/)
  assert.equal(EN['ws.ai.local.warn'], 'This model runs on your computer. It is smaller than the cloud models and makes more mistakes, so check its answers.')
  assert.match(block, /L\.setSwitch\(\{ cloud_fallback: on \}\)/)
})

// ------------------------------------------------------------------ E7: the window says one thing at a time

test('E7: the state of each row and the line "Answering you now" come from the one state and the one setting', async () => {
  const { answeringNow, providerWord } = await import('./modelChoice.js')
  const setting = { kinds: [{ kind: 'conversation', resolved: { model: 'claude-sonnet-5' } }], models: [{ id: 'claude-sonnet-5', label: 'Claude Sonnet 5' }] }
  const local = { state: { saved: true, name: 'qwen3.5:9b', model: 'qwen3.5:9b' } }
  assert.deepEqual(answeringNow(setting, { state: 'works', local: null }, local), { model: 'Claude Sonnet 5', where: 'cloud' })
  assert.deepEqual(answeringNow(setting, { state: 'works', local: { mode: 'full' } }, local), { model: 'qwen3.5:9b', where: 'local' })
  assert.equal(answeringNow(setting, { state: 'no_key', local: { mode: 'talk_only' } }, local), null, 'one that is off answers nothing')
  assert.equal(answeringNow(setting, { state: 'no_key', local: null }, { state: null }), null)
  const ai = { providers: [{ provider: 'openai', state: 'no_credit' }, { provider: 'google', state: 'key_rejected' }, { provider: 'anthropic', state: 'works' }] }
  assert.deepEqual(['anthropic', 'openai', 'google'].map((p) => providerWord(ai, p, {})), ['ready', 'noCredit', 'rejected'])
  assert.equal(providerWord({ providers: [] }, 'openai', { connected: false }), 'noKey')
})

test('E7: the state words of the rows and of the local row exist, and the local row is one of five states', async () => {
  const { localRow } = await import('./modelChoice.js')
  for (const w of ['ready', 'noKey', 'notRunning', 'empty', 'rejected', 'noCredit', 'notInUse']) assert.ok(EN[`ws.ai.row.${w}`], w)
  assert.equal(localRow({ state: null }), null)
  assert.equal(localRow({ state: { self_hosted: false } }), null)
  assert.deepEqual(localRow({ state: { self_hosted: true }, found: { state: 'nothing' } }), { word: 'notRunning', button: 'look' })
  assert.deepEqual(localRow({ state: { self_hosted: true }, found: { state: 'found', count: 2 } }), { word: 'ready', button: 'open' })
  assert.deepEqual(localRow({ state: { self_hosted: true }, found: { state: 'found', count: 0 } }), { word: 'empty', button: 'open' })
  assert.deepEqual(localRow({ state: { self_hosted: true, saved: true }, found: null }), { word: 'ready', button: 'open' })
  assert.deepEqual(localRow({ state: { self_hosted: true, saved: true, allowed: false }, found: null }), { word: 'notInUse', button: 'open' })
})

test('E7: nothing of the old window is lost: every old control has its place (list in the hand-back), and Recent requests moved to Usage', () => {
  const win = readFileSync(new URL('./ModelsWindow.jsx', import.meta.url), 'utf8')
  const block = readFileSync(new URL('./LocalModelBlock.jsx', import.meta.url), 'utf8')
  const usage = readFileSync(new URL('./UsageWindow.jsx', import.meta.url), 'utf8')
  // the controls of the old window, each still drawn somewhere
  for (const part of ['KindSection', 'ModelFold', 'KeyDialog', 'MovedNotes', 'client.refresh()']) assert.ok(win.includes(part), part)
  for (const part of ['L.detect', 'L.use', 'L.test', 'L.startCheck', 'L.stopCheck', 'L.saveKey', 'L.removeKey', 'L.remove', 'cloud_fallback', 'chat_on']) assert.ok(block.includes(part), part)
  assert.doesNotMatch(win, /RequestLog/)
  assert.match(usage, /<RequestLog /)
})

test('E8: the time left, the bar and when a finished check is news', async () => {
  const { leftWords, filled, unseen, noticeWords } = await import('./checkLine.js')
  assert.equal(leftWords(null), null)
  assert.deepEqual(leftWords(20), { key: 'ws.ai.local.check.leftLess', params: {} })
  assert.deepEqual(leftWords(61), { key: 'ws.ai.local.check.left', params: { minutes: 2 } })
  assert.deepEqual(leftWords(600), { key: 'ws.ai.local.check.left', params: { minutes: 10 } })
  assert.equal(filled({ n: 15, total: 30 }), 0.5)
  assert.equal(filled({ n: 40, total: 30 }), 1)
  assert.equal(filled(null), 0)
  const done = { phase: 'done', id: 7, labelled: 28, of: 30 }
  assert.equal(unseen(done, ''), true)
  assert.equal(unseen(done, '7'), false)                                  // opened once: not news again
  assert.equal(unseen({ phase: 'running', id: 7 }, ''), false)
  assert.equal(unseen({ phase: 'stopped', id: 7 }, ''), false)            // the person stopped it themselves
  assert.equal(unseen({ phase: 'interrupted', id: 8 }, '7'), true)
  assert.equal(noticeWords(done).key, 'hud.ai.check.done')
  assert.equal(noticeWords({ phase: 'failed' }).key, 'hud.ai.check.failed')
  assert.equal(noticeWords({ phase: 'interrupted' }).key, 'hud.ai.check.interrupted')
  const en = JSON.parse((await import('node:fs')).readFileSync(new URL('../i18n/locales/en.json', import.meta.url), 'utf8'))
  assert.equal(en['ws.ai.local.check.closeLine'], 'You can close this window. Kalmex tells you when it is done.')
  assert.equal(en['ws.ai.local.check.runFailed.stuck'], 'The model server is stuck. Restart Ollama, then check again.')
})

test('a provider\'s models stand newest first, a dated copy of a listed model is left out, the one in use never (owner, 16 Dec)', async () => {
  const { newestFirst } = await import('./modelChoice.js')
  const ids = (list, using) => newestFirst(list, using).map((m) => m.id)
  const openai = [['gpt-4.1', '2025-04-14'], ['gpt-4.1-2025-04-14', '2025-04-14'], ['gpt-4o-2024-08-06', '2024-08-06'], ['gpt-4o', '2024-05-13'], ['gpt-6.3-astra', '2026-11-20']]
    .map(([id, released]) => ({ id, name: id, released }))
  assert.deepEqual(ids(openai), ['gpt-6.3-astra', 'gpt-4.1', 'gpt-4o'])
  assert.deepEqual(ids(openai, 'gpt-4.1-2025-04-14'), ['gpt-6.3-astra', 'gpt-4.1', 'gpt-4.1-2025-04-14', 'gpt-4o'])
  const google = ['gemini-3.8-flash', 'gemini-4-neon', 'gemini-3.5-flash-lite'].map((id) => ({ id, name: id }))     // no dates
  assert.deepEqual(ids(google), ['gemini-4-neon', 'gemini-3.8-flash', 'gemini-3.5-flash-lite'])
  assert.deepEqual(ids([{ id: 'claude-x-1-20250101', name: 'x' }]), ['claude-x-1-20250101'])     // listed only by its dated name: it stays
})

test('measured figures: a whole-call median where this business has calls, "not measured yet" where it has none', () => {
  const view = structuredClone(FIX.owner)
  const sonnet = view.models.find(m => m.id === SONNET)
  const opus = view.models.find(m => m.id === OPUS)
  sonnet.measured = { status: 'measured', calls: 7, median_seconds: 3.46, median_usd: 0.0123 }
  opus.measured = { status: 'not_measured_yet' }
  assert.equal(speedText(t, view, 'conversation', SONNET), 'median 3.5 s a call')
  assert.match(costText(t, view, 'conversation', SONNET), /^median \$0\.0\d+ a call, measured on 7 calls$/)
  assert.equal(speedText(t, view, 'conversation', OPUS), '')
  sonnet.measured = { status: 'not_measured_yet' }
  assert.equal(speedText(t, view, 'conversation', SONNET), '1.4 s to start')
  assert.equal(costText(t, view, 'conversation', OPUS), '$4.00 in, $20.00 out per million tokens', 'a price list is no measurement')
  // a view that carries no figures (they could not be read) keeps what it showed before
  assert.equal(speedText(t, FIX.owner, 'conversation', SONNET), '1.4 s to start')
  // no figure and no price: the words, never an empty cell
  opus.prices = null
  opus.cost = {}
  assert.equal(costText(t, view, 'conversation', OPUS), 'not measured yet')
})
