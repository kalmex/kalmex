// B5 piece P4a, the conversation screen: unit tests on recorded frame sequences
// against the one contract, written before the build (P4A-SPEC.md 8).
//
// Each test first asks for the P4a code it tests (`seams`): while it is missing the test FAILS with "feature missing:
// ..." (never an error). The validator self-tests at the top pass now: they prove the contract and its JS reader are
// not empty words (a validator that accepts everything would let a wrong screen pass).
import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { SCREEN_FILES, screenSource } from './screenSource.mjs'
import { KINDS, MESSAGES, SCHEMA, VIEWS, kindOf, messageKind, problems } from './frameContract.mjs'

const FIXTURES = JSON.parse(readFileSync(new URL('../../../../docs/evidence/b5/frames.fixtures.json', import.meta.url), 'utf8'))
const ME = 'p1'
const unwrap = (f) => (f && typeof f === 'object' && 'bad' in f && 'frame' in f ? f.frame : f)

async function seams(file, ...names) {
  const mod = await import(file)
  for (const n of names) if (mod[n] === undefined) assert.fail(`feature missing: ${file.replace('./', '')} ${n}`)
  return mod
}
const STATE_SEAMS = ['FRAME_KINDS', 'SCREEN_VIEWS', 'reduce', 'initialState', 'columnRows', 'viewOf', 'whyOf', 'choicesOf', 'costOf']

// ------------------------------------------------------------------ the contract itself (green: pins the validator)

test('contract: its own examples are valid, and every fixture frame is valid for the screen unless marked bad', () => {
  for (const [kind, frame] of Object.entries(SCHEMA.examples)) {
    assert.equal(kindOf(frame), kind, kind)
    assert.deepEqual(problems(frame, 'sender'), [], kind)
  }
  for (const c of FIXTURES.cases) {
    for (const f of c.frames) {
      if ('bad' in f) assert.notDeepEqual(problems(f.frame, 'receiver'), [], `${c.name}: marked bad but valid: ${f.bad}`)
      else assert.deepEqual(problems(f, 'receiver'), [], `${c.name}: ${JSON.stringify(f).slice(0, 100)}`)
    }
  }
})

test('contract: near misses are refused (extra key, wrong type, missing field, a part with no place, an unknown writer)', () => {
  const ok = SCHEMA.examples['text.conversation']
  assert.notDeepEqual(problems({ ...ok, extra: 1 }), [])
  assert.notDeepEqual(problems({ ...ok, at: '0' }), [])
  assert.notDeepEqual(problems({ ...ok, attempt: 0 }), [])
  const { generation, ...noGeneration } = ok
  assert.ok(generation)
  assert.notDeepEqual(problems(noGeneration, 'sender'), [], 'the role must send the generation')
  assert.deepEqual(problems(noGeneration, 'receiver'), [], 'the screen accepts a legacy frame without it')
  assert.notDeepEqual(problems({ ...ok, part: 'cannot' }, 'receiver'), [])
  assert.equal(kindOf({ ...ok, by: 'model' }), null)
  assert.notDeepEqual(problems({ ...SCHEMA.examples.drop, drop: false }), [])
  const outcome = SCHEMA.examples['request.outcome']
  assert.notDeepEqual(problems({ ...outcome, data: { ...outcome.data, outcome: 'maybe' } }), [])
  const routing = { ...outcome.data.routing }
  delete routing.tainted
  assert.notDeepEqual(problems({ ...outcome, data: { ...outcome.data, routing } }, 'sender'), [])
  assert.deepEqual(problems({ ...outcome, data: { ...outcome.data, routing } }, 'receiver'), [])
  assert.notDeepEqual(problems({ ...outcome, surprise: true }), [], 'the envelope is closed')
  assert.equal(messageKind('POST', '/brain/v2/chats/c1/requests', { id: 'a', message: 'Hi', origin: 'form', origin_ref: 'q', values: { choice: 0 } }), 'send.form')
  assert.equal(messageKind('POST', '/brain/v2/chats/c1/requests', { id: 'a', message: 'Hi', work_item_id: 'w1' }), null)
  assert.equal(messageKind('POST', '/brain/v2/chats/c1/requests', { id: 'a', message: 'Hi', origin: 'form', origin_ref: 'q', values: { choice: 0, target: 'w9' } }), null)
  assert.equal(messageKind('POST', '/brain/v2/chats/c1/warm', null), 'warm')
  assert.equal(messageKind('GET', '/brain/v2/chats/c1/stream?after=12', null), 'stream')
})

test('contract: the screen draws model text through the kit\'s Markdown only, never as raw markup (source rule)', () => {
  for (const file of [...SCREEN_FILES, 'requestState.js', 'requestStream.js', 'answerBlocks.js']) {
    const src = readFileSync(new URL(file, import.meta.url), 'utf8')
    assert.doesNotMatch(src, /dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|new Function|eval\(/, file)
  }
})

// ------------------------------------------------------------------ the screen against the contract (red until P4a)

test('the screen handles exactly the frame kinds of the contract, and its views are the contract\'s', async () => {
  const st = await seams('./requestState.js', 'FRAME_KINDS', 'SCREEN_VIEWS')
  assert.deepEqual([...st.FRAME_KINDS].sort(), [...KINDS].sort(), 'a handled kind that is not in the contract, or a contract kind not handled')
  assert.deepEqual([...st.SCREEN_VIEWS], [...VIEWS])
})

test('a memory-hidden note advances the cursor with only the chat-level code', async () => {
  const { applyEvent, initialState } = await seams('./requestState.js', 'applyEvent', 'initialState')
  const before = initialState()
  const note = SCHEMA.examples['memory.hidden']
  assert.deepEqual(applyEvent(before, note), { ...before, cursor: note.seq })
  for (const invalid of [
    { ...note, request_id: 'q1' },
    { ...note, data: { code: 'forgotten', message: 'Extra text' } },
    { ...note, data: { code: 'unknown' } },
  ]) {
    assert.deepEqual(applyEvent(before, invalid), { ...before, cursor: note.seq, ignored: 1 })
  }
})

test('the screen sends only the messages of the contract', async () => {
  const s = await seams('./requestStream.js', 'SENT_KINDS', 'requestBody', 'formTap')
  assert.deepEqual([...s.SENT_KINDS].sort(), Object.keys(MESSAGES).sort())
  const path = '/brain/v2/chats/c1/requests'
  assert.equal(messageKind('POST', path, s.requestBody({ id: 'r1', message: 'Hi', freeMs: 42 })), 'send.person')
  assert.equal(s.requestBody({ id: 'r1', message: 'Hi', freeMs: 42 }).client_free_ms, 42)
  const rewrite = s.requestBody({ id: 'r3', message: 'Write it again', values: { regenerate: 'r1' } })
  assert.equal(messageKind('POST', path, rewrite), 'send.person')
  assert.equal(rewrite.regenerate, 'r1')
  assert.equal(messageKind('POST', path, s.requestBody({ id: 'r2', message: 'Hi', origin: 'retry', originRef: 'r1' })), 'send.retry')
  const tap = s.formTap({ formId: 'q2', index: 0, label: 'Stop Solar tenders' })
  assert.equal(messageKind('POST', path, s.requestBody(tap)), 'send.form')
  assert.deepEqual(s.requestBody(tap).values, { choice: 0 })
  assert.equal(s.requestBody(tap).origin_ref, 'q2')
  assert.equal(s.formTap({ formId: 'q2', index: 0, label: 'Stop Solar tenders' }, [{ ...tap, status: 'waiting' }]).id, tap.id, 'one id per form per screen')
  assert.notEqual(s.formTap({ formId: 'q7', index: 0, label: 'Stop' }, [{ ...tap, status: 'waiting' }]).id, tap.id)
})

test('the model selector client sends the contracted messages', async () => {
  const { createModelsClient } = await import('../../shell/workspace/modelsClient.js')
  const messages = []
  const backend = { request: async (path, { method = 'GET', body } = {}) => {
    messages.push(messageKind(method, path, body ? JSON.parse(body) : null))
    return Response.json({})
  } }
  const client = createModelsClient({ backend })
  await client.view()
  await client.view('c1')
  await client.pick('chat', 'conversation', 'model-a', 'c1')
  await client.unpick('chat', 'conversation', 'c1')
  await client.closeMoved('m1')
  assert.deepEqual(messages, ['models', 'models.chat', 'models.pick', 'models.unpick', 'models.moves.seen'])
})

for (const c of FIXTURES.cases) {
  test(`fixture: ${c.name} [${c.attacks.join(', ')}]`, async () => {
    const st = await seams('./requestState.js', ...STATE_SEAMS)
    let state = st.initialState()
    let gap = false
    const checks = [...c.checks].sort((a, b) => a.after - b.after)
    let i = 0
    for (const check of checks) {
      for (; i < check.after; i += 1) ({ state, gap } = st.reduce(state, unwrap(c.frames[i])))
      const at = `${c.name} after frame ${check.after}`
      for (const [rid, want] of Object.entries(check.view || {})) assert.equal(st.viewOf(state, rid, { me: c.me || ME }), want, `${at}: view of ${rid}`)
      for (const [rid, want] of Object.entries(check.live || {})) {
        const row = st.columnRows(state).find(r => r.request.id === rid && !r.late)
        const live = row && row.live ? row.live.text : null
        assert.equal(live || null, want, `${at}: live words of ${rid}`)
      }
      for (const [rid, want] of Object.entries(check.answer || {})) assert.equal(state.requests[rid].answer.text, want, `${at}: answer of ${rid}`)
      for (const [rid, want] of Object.entries(check.why || {})) assert.equal(st.whyOf(state.requests[rid]), want, `${at}: dot of ${rid}`)
      for (const [rid, want] of Object.entries(check.cost || {})) assert.deepEqual(st.costOf(state.requests[rid]), want, `${at}: cost of ${rid}`)
      for (const [rid, want] of Object.entries(check.choices || {})) {
        const got = st.choicesOf(state, rid, { me: c.me || ME })
        if (want === null) assert.equal(got, null, `${at}: choices of ${rid}`)
        else {
          assert.ok(got, `${at}: choices of ${rid}`)
          assert.deepEqual({ purpose: got.purpose, action: got.action ?? null, options: got.options.map(o => o.label), tappable: got.tappable }, want, `${at}: choices of ${rid}`)
          assert.deepEqual(got.options.map(o => o.index), want.options.map((_, n) => n))
        }
      }
      if ('rows' in check) assert.deepEqual(st.columnRows(state).map(r => r.key), check.rows, `${at}: rows`)
      if ('ignored' in check) assert.equal(state.ignored || 0, check.ignored, `${at}: frames ignored as out of the contract`)
      if ('cursor' in check) assert.equal(state.cursor, check.cursor, `${at}: cursor`)
      if ('gap' in check) assert.equal(gap, check.gap, `${at}: gap`)
    }
  })
}

test('every fixture: the durable events applied a second time change nothing (reload, reconnect, two tabs)', async () => {
  const st = await seams('./requestState.js', ...STATE_SEAMS)
  for (const c of FIXTURES.cases) {
    const frames = c.frames.filter(f => !('bad' in f))
    const once = frames.reduce((s, f) => st.reduce(s, f).state, st.initialState())
    const again = frames.filter(f => Number.isInteger(f.seq)).reduce((s, f) => st.reduce(s, f).state, once)
    assert.deepEqual(again, once, c.name)
  }
})

test('a tap moves the confirm to tapped until form.answered, and only the author can tap', async () => {
  const st = await seams('./requestState.js', ...STATE_SEAMS)
  const c = FIXTURES.cases.find(x => x.name.startsWith('the one-tap confirm'))
  let s = st.initialState()
  for (const f of c.frames.slice(0, 10)) s = st.reduce(s, f).state
  assert.equal(st.viewOf(s, 'q2', { me: ME }), 'confirm')
  assert.equal(st.viewOf(s, 'q2', { me: ME, tapped: new Set(['q2']) }), 'tapped')
  assert.equal(st.choicesOf(s, 'q2', { me: ME, tapped: new Set(['q2']) }).tappable, false)
  assert.equal(st.choicesOf(s, 'q2', { me: 'someone-else' }).tappable, false)
  for (const f of c.frames.slice(10, 12)) s = st.reduce(s, f).state
  assert.equal(st.viewOf(s, 'q2', { me: ME, tapped: new Set(['q2']) }), 'answered')
})

test('a request only in the outbox is sending; every view of the contract is reachable', async () => {
  const st = await seams('./requestState.js', ...STATE_SEAMS)
  assert.equal(st.viewOf(st.initialState(), 'x1', { me: ME, item: { id: 'x1', status: 'waiting', message: 'Hi' } }), 'sending')
  const seen = new Set(['sending', 'tapped'])
  for (const c of FIXTURES.cases) {
    let s = st.initialState()
    for (const f of c.frames) {
      s = st.reduce(s, unwrap(f)).state
      for (const rid of s.order) seen.add(st.viewOf(s, rid, { me: c.me || ME }))
    }
  }
  assert.deepEqual([...seen].sort(), [...VIEWS].sort())
})

test('warm: on focus and on the first keystroke, at most once per 2 s per chat, only with a chat id, never retried', async () => {
  const s = await seams('./requestStream.js', 'createWarm', 'WARM_GAP_MS')
  assert.equal(s.WARM_GAP_MS, 2000)
  let t = 0
  const posts = []
  const backend = { request: async (path, init = {}) => { posts.push([init.method, path, init.body ?? null]); if (posts.length === 1) throw new TypeError('Failed to fetch'); return { status: 204 } } }
  const none = s.createWarm({ backend, cid: null, now: () => t })
  await none.ping()
  assert.equal(posts.length, 0, 'no chat id: no ping')
  const warm = s.createWarm({ backend, cid: 'c1', now: () => t })
  await warm.ping(); await warm.ping()
  t = 1999; await warm.ping()
  assert.equal(posts.length, 1, 'once per 2 s, and a failed ping is not retried')
  t = 2000; await warm.ping()
  assert.equal(posts.length, 2)
  for (const [method, path, body] of posts) assert.equal(messageKind(method, path, body), 'warm')
})

test('client_free_ms rides with the person\'s message, the same on every post of it', async () => {
  const s = await seams('./requestStream.js', 'requestBody', 'createOutbox')
  const bodies = []
  let n = 0
  const backend = { request: async (path, init) => { bodies.push(JSON.parse(init.body)); n += 1; return n === 1 ? { status: 429 } : { status: 202, json: async () => ({ request_id: bodies[0].id, writer: 'started' }) } } }
  const { testClock } = await import('./deliveryFakes.mjs')
  const clock = testClock()
  const box = s.createOutbox({ storage: null, backend, cid: 'c1', sleep: clock.sleep, now: clock.now, online: () => new Promise(() => {}), offline: () => false })
  box.send('Hello', { id: 'r1', freeMs: 37 })
  await clock.pass(10000)
  box.stop()
  assert.ok(bodies.length >= 2)
  for (const b of bodies) {
    assert.equal(messageKind('POST', '/brain/v2/chats/c1/requests', b), 'send.person')
    assert.equal(b.client_free_ms, 37)
  }
})

test('the screen\'s words are in P4a\'s own text file, English, every key the column asks for', async () => {
  const file = new URL('./locales/en.json', import.meta.url)
  if (!existsSync(file)) assert.fail('feature missing: frontend/src/hud/chat2/locales/en.json (P4a\'s text keys)')
  const own = JSON.parse(readFileSync(file, 'utf8'))
  const shell = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
  const need = ['hud.chat2.whyLabel', 'hud.chat2.why.conversation_fixed', 'hud.chat2.why.stepped_up_rule', 'hud.chat2.why.stepped_up_unsure',
    'hud.chat2.why.fallback', 'hud.chat2.why.form', 'hud.chat2.why.chosen_by_person', 'hud.chat2.why.chosen_by_business',
    'hud.chat2.choiceSent', 'hud.chat2.alreadyAnswered', 'hud.chat2.formElsewhere', 'hud.chat2.cost', 'hud.chat2.costAbout',
    'hud.chat2.priorWork']
  for (const k of need) assert.ok(typeof own[k] === 'string' && own[k].length, `missing ${k}`)
  for (const k of Object.keys(own)) {
    assert.ok(k.startsWith('hud.chat2.'), k)
    assert.ok(!(k in shell), `${k} is in the shell's file too: one place only`)
    assert.doesNotMatch(own[k], new RegExp('[' + String.fromCharCode(0x2013, 0x2014) + ']'), k)
  }
  assert.match(own['hud.chat2.costAbout'], /\{\{amount\}\}/)
  const src = screenSource()
  for (const [, key] of src.matchAll(/t\('(hud\.chat2\.[\w.]+)'/g)) assert.ok(own[key] || shell[key] || shell[`${key}_other`], `missing ${key}`)
})
