// B5 piece P4a, the conversation screen: one journey through the real ChatColumn (react-test-renderer, fake kit and
// translations of deliveryFakes.mjs) over a fake stream, written before the build (P4A-SPEC.md 8). It walks what the
// person sees: the warm ping, a free composer, first words, the committed answer and its dot, markup kept as text, the
// one-tap confirm, a confirm of another member, work with Stop racing its end, and "about" on a cost. Every call the
// screen makes must be a message of the contract, and every frame fed is one.
//
// Red until P4a: it first asks for the P4a seams and fails with "feature missing: ..." while they are absent.
import test from 'node:test'
import assert from 'node:assert/strict'
import React from 'react'
import { act, create } from 'react-test-renderer'
import { byTestId, feed, loadColumn, memoryStorage, routeAnswer, shown, testClock } from './deliveryFakes.mjs'
import { messageKind, problems } from './frameContract.mjs'

const AT = '2026-11-17T10:00:00Z'
const ME = 'p1'
const ev = (seq, type, rid, data) => ({ seq, type, request_id: rid, at: AT, data })
const routing = (reason = 'conversation_fixed', tainted = false) => ({ conversation: 'claude-sonnet-5-5@low', reason,
  fallback_from: null, retries: 0, first_word_ms: 900, tainted })
const received = (seq, rid, message, author = ME, rseq = seq) => ev(seq, 'request.received', rid,
  { author_id: author, message, origin: 'person', origin_ref: null, request_seq: rseq })
const answer = (seq, rid, kind, text, extra = {}) => ev(seq, 'answer.committed', rid, { kind, text, text_chars: text.length,
  written_by: 'conversation', work_item_id: null, form: null, control: null, cannot: null, notes: [], links: [], outputs: [],
  option: '', cost_usd: null, reply_to_seq: 1, ...extra })
const words = (rid, at, text, attempt = 1, generation = 1) => ({ type: 'text', request_id: rid, part: 'answer', by: 'conversation',
  at, text, attempt, generation })
const confirmForm = (rid, label) => ({ form_id: rid, title: 'Confirm', for_tool: null, work_item_id: 'w1', purpose: 'confirm',
  action: 'stop', fields: [{ key: 'confirm', kind: 'choice', required: true, options: [label] }] })

async function seams() {
  const st = await import('./requestState.js')
  for (const n of ['viewOf', 'whyOf', 'choicesOf', 'costOf', 'FRAME_KINDS']) if (st[n] === undefined) assert.fail(`feature missing: requestState.js ${n}`)
  const rs = await import('./requestStream.js')
  for (const n of ['createWarm', 'requestBody', 'formTap', 'SENT_KINDS']) if (rs[n] === undefined) assert.fail(`feature missing: requestStream.js ${n}`)
}

test('journey: warm, first words, the answer and its dot, markup as text, one-tap confirm, Stop racing the end, "about"', { timeout: 60000 }, async () => {
  await seams()
  const clock = testClock()
  const stream = feed()
  const calls = []
  const fed = []
  let warmed
  const nextWarm = () => new Promise(resolve => { warmed = resolve })
  const push = async (frames) => {
    for (const f of frames) assert.deepEqual(problems(f, 'sender'), [], `a fed frame outside the contract: ${JSON.stringify(f)}`)
    fed.push(...frames)
    await act(async () => { stream.push(frames); await clock.settle() })
  }
  const reply = (status, body) => ({ status, headers: { get: () => null }, json: async () => body })
  const backend = {
    json: async (path, init = {}) => {
      // the shell's own read, no call of the chat: only a model on the person's own computer is warmed
      if (path === '/ai/state') return { state: 'works', local: { mode: 'full', model: 'own-model' } }
      calls.push({ method: init.method || 'GET', path, body: init.body ? JSON.parse(init.body) : null })
      // S18 - WORK-HANDOFF-S1-FIX M1: once the work answered, its request's charge is read (the ledger total, estimated)
      if (path.endsWith('/charge')) return { recorded: true, total_usd: 0.124, basis: 'estimated', open: 0, charges: 2,
        parts: [{ part: 'conversation', cost_usd: 0.004, open: 0 }, { part: 'work', cost_usd: 0.12, open: 0 }],
        models: [{ part: 'conversation', provider: 'anthropic', model: 'claude-sonnet-5-5', cost_usd: 0.004 },
          { part: 'work', provider: 'anthropic', model: 'claude-opus-5-5', cost_usd: 0.12 }] }
      return path === '/history/resume?compact=true' ? { thread: { id: 'c1' } } : {}
    },
    request: async (path, init = {}) => {
      const body = init.body ? JSON.parse(init.body) : null
      calls.push({ method: init.method || 'GET', path, body })
      if (path.includes('/stream')) return stream.response(init.signal)
      if (path.endsWith('/warm')) {
        warmed()
        return reply(204, null)
      }
      if (path.includes('/stop')) return reply(409, { detail: 'not_now' })        // the answer ended first
      return reply(202, routeAnswer(body && body.id))
    },
  }
  stream.push([{ type: 'ready', after: 0 }])
  const ChatColumn = await loadColumn(memoryStorage(), { globals: { testWorkspace: { id: 'w1' } } })
  const delivery = { sleep: clock.sleep, now: clock.now, storage: null, online: () => new Promise(() => {}), offline: () => false }
  let ui
  await act(async () => { ui = create(React.createElement(ChatColumn, { backend, delivery, me: ME })) })
  // a failed check must still end the screen, or its timers keep the file running until it is killed (fix round 1)
  try {
    await act(async () => clock.settle())
    const input = () => byTestId(ui, 'chat2-input')[0]
    const warms = () => calls.filter(c => c.path.endsWith('/warm')).length

    const focused = nextWarm()
    // the warm ping: on focus, at most once per 2 s; again on the first keystroke after that
    await act(async () => { input().props.onFocus && input().props.onFocus({}) ; await clock.settle() })
    await act(async () => { input().props.onFocus && input().props.onFocus({}) ; await clock.settle() })
    await focused
    assert.equal(warms(), 1, 'one warm ping on focus, none on a second focus within 2 s')
    const typed = nextWarm()
    await act(async () => clock.pass(2000))
    await act(async () => { input().props.onChange({ target: { value: 'H' } }); await clock.settle() })
    await typed
    assert.equal(warms(), 2, 'the first keystroke warms again after 2 s')

    // send: the composer is free at once and stays free while the reply streams (T3)
    await act(async () => { input().props.onChange({ target: { value: 'Hi there' } }); await clock.settle() })
    await act(async () => { byTestId(ui, 'chat2-send')[0].props.onClick({}); await clock.settle() })
    const sent = calls.filter(c => c.path.endsWith('/requests'))
    assert.equal(sent.length, 1)
    const q1 = sent[0].body.id
    assert.ok(Number.isInteger(sent[0].body.client_free_ms), 'client_free_ms rides with the message')
    assert.equal(input().props.value, '')
    const markup = '<img src=x onerror=alert(1)> <script>alert(2)</script> [pay](javascript:alert(3))'
    await push([received(1, q1, 'Hi there'), words(q1, 0, 'Hello. '), words(q1, 7, markup)])
    assert.ok(!input().props.disabled, 'the composer is never disabled by a pending reply')
    const streaming = byTestId(ui, 'chat2-answer').filter(n => n.props['data-state'] === 'streaming')
    assert.equal(streaming.length, 1)
    assert.ok(shown(ui).includes(markup), 'markup is drawn as the same characters')
    const media = ui.root.findAll(n => ['img', 'script', 'a', 'iframe'].includes(n.type))
    assert.deepEqual(media.map(n => [n.type, n.props.className, n.props.src]),
      [['img', 'k-exchange__orb', '/kalmex-core.png']], 'only the static speaker image, no element made from model text')
    assert.equal(byTestId(ui, 'chat2-why').length, 0, 'no dot before the answer is committed')
    await push([ev(2, 'request.outcome', q1, { outcome: 'answer', basis: 'social', routing: routing() }),
      answer(3, q1, 'answer', `Hello. ${markup}`), ev(4, 'request.state', q1, { state: 'answered', failure: null })])
    const committed = byTestId(ui, 'chat2-answer').filter(n => n.props['data-state'] === 'committed')
    assert.equal(committed.length, 1, 'the answer is drawn once')
    const dots = byTestId(ui, 'chat2-why')
    assert.equal(dots.length, 1)
    assert.equal(dots[0].props['data-reason'], 'conversation_fixed')
    assert.equal(shown(ui).split(markup).length - 1, 1, 'the words are not drawn twice')

    // the one-tap confirm (a tainted turn): one button, the tap posts a form request with the choice and no target
    await push([received(5, 'q2', 'How is it going?', ME, 2), ev(6, 'request.outcome', 'q2', { outcome: 'ask', basis: 'board', routing: routing('conversation_fixed', true) }),
      answer(7, 'q2', 'ask', 'This came from text Kalmex read. Tap to stop it.', { form: confirmForm('q2', 'Stop Solar tenders'), reply_to_seq: 2 }),
      ev(8, 'request.state', 'q2', { state: 'answered', failure: null })])
    const choice = byTestId(ui, 'chat2-choice')
    assert.equal(choice.length, 1, 'one button for the one choice')
    assert.equal(choice[0].props['data-index'], 0)
    assert.ok(shown(ui).includes('Stop Solar tenders'))
    await act(async () => { choice[0].props.onClick(); await clock.settle() })
    const taps = calls.filter(c => c.path.endsWith('/requests') && c.body && c.body.origin === 'form')
    assert.equal(taps.length, 1)
    assert.deepEqual(taps[0].body.values, { choice: 0 })
    assert.equal(taps[0].body.origin_ref, 'q2')
    assert.equal(byTestId(ui, 'chat2-choice').length, 0, 'tapped: the button is gone')
    assert.equal(byTestId(ui, 'chat2-choice-sent').length, 1)
    await push([ev(9, 'request.received', taps[0].body.id, { author_id: ME, message: 'Stop Solar tenders',
        origin: 'form', origin_ref: 'q2', request_seq: 3 }),
      ev(10, 'form.answered', 'q2', { form_request_id: 'q2', by_request_id: taps[0].body.id })])
    assert.equal(byTestId(ui, 'chat2-choice-sent').length, 0)

    // a confirm of another member in a shared chat: drawn as words, never a button here
    await push([received(11, 'q4', 'Their question', 'p2', 4), ev(12, 'request.outcome', 'q4', { outcome: 'ask', basis: 'board', routing: routing('conversation_fixed', true) }),
      answer(13, 'q4', 'ask', 'Tap to stop it.', { form: confirmForm('q4', 'Stop Their work'), reply_to_seq: 4 })])
    assert.equal(byTestId(ui, 'chat2-choice').length, 0)

    // an answer being written has Stop; the stop is answered 409 because the answer ended first: no failure line, the end stands
    await push([received(14, 'q3', 'Find tenders', ME, 5), words('q3', 0, 'Three ')])
    const stop = byTestId(ui, 'chat2-stop')
    assert.equal(stop.length, 1)
    await act(async () => {
      stop[0].props.onClick()
      stream.push([ev(15, 'request.outcome', 'q3', { outcome: 'answer', basis: 'knowledge', routing: routing() }),
        answer(16, 'q3', 'answer', 'Three tenders.', { reply_to_seq: 5 }), ev(17, 'request.state', 'q3', { state: 'answered', failure: null }),
        ev(18, 'request.charged', 'q3', { recorded: true, total_usd: 0.124, basis: 'estimated', open: 0, charges: 1,
          parts: [{ part: 'conversation', cost_usd: 0.124, open: 0 }], models: [] })])
      await clock.settle()
    })
    await act(async () => clock.pass(1000))
    assert.equal(byTestId(ui, 'chat2-stop-failed').length, 0, 'a stop that lost the race to the end shows no failure')
    assert.equal(byTestId(ui, 'chat2-stop').length, 0)
    // chat screen slice 1: the cost sits in the one reply dot's popover (one dot per reply)
    assert.equal(byTestId(ui, 'chat2-cost').length, 0, 'the cost waits closed behind the dot')
    const workDot = byTestId(ui, 'chat2-why').at(-1)
    await act(async () => { workDot.props.onClick(); await clock.settle() })
    const cost = byTestId(ui, 'chat2-cost')
    assert.equal(cost.length, 1)
    assert.ok(cost[0].children.some(c => typeof c === 'string' && c.includes('about')))
    assert.equal(cost[0].props['data-basis'], 'estimated', 'an estimated cost is shown as "about"')

    // every call the screen made is a message of the contract
    for (const c of calls) assert.ok(messageKind(c.method, c.path, c.body), `a call outside the contract: ${c.method} ${c.path} ${JSON.stringify(c.body)}`)
  } finally {
    await act(async () => ui.unmount())
  }
})
