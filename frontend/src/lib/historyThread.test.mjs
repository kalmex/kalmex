// The rules of the history screen: pages merge without losing or doubling a message,
// a reply that did not finish is never shown as an answer, and the words exist in English and Hebrew.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import en from '../shell/i18n/locales/en.json' with { type: 'json' }
import he from '../shell/i18n/locales/he.json' with { type: 'json' }
import { WAITING_FOR_THE_LANGUAGE_SYSTEM } from '../shell/i18n/englishOnly.js'
import { neverUsed, dirOf, lines, mergeNewest, mergeOlder, streamedReply, t, view } from './historyThread.js'

const turn = (n, extra = {}) => [
  { id: `t${n}:message`, turn_id: `t${n}`, role: 'user', mine: true, content: `message ${n}`, state: 'done', pending: false },
  { id: `t${n}:reply`, turn_id: `t${n}`, role: 'assistant', complete: true, content: `reply ${n}`, ...extra },
]

test('paging back through 5,000 messages loses none and doubles none', () => {
  const all = []
  for (let n = 1; n <= 2500; n++) all.push(...turn(n))
  // pages of 50 messages, newest first, each page in reading order; every page overlaps the next one
  // by two messages (as when a new message arrives while scrolling)
  let shown = all.slice(-50)
  for (let end = all.length - 50; end > 0; end -= 48) {
    const page = all.slice(Math.max(0, end - 48), end + 2)
    shown = mergeOlder(shown, page)
  }
  assert.equal(shown.length, 5000)
  assert.equal(new Set(shown.map(m => m.id)).size, 5000)
  assert.deepEqual(shown.map(m => m.id), all.map(m => m.id))
})

test('a refreshed newest page updates messages in place and adds a reply after its message', () => {
  const before = [...turn(1), { id: 't2:message', turn_id: 't2', role: 'user', content: 'still writing', pending: true, state: 'working' }]
  const after = mergeNewest(before, [
    { id: 't2:message', turn_id: 't2', role: 'user', content: 'still writing', pending: false, state: 'done' },
    { id: 't2:reply', turn_id: 't2', role: 'assistant', complete: true, content: 'finished' },
    ...turn(3),
  ])
  assert.deepEqual(after.map(m => m.id), ['t1:message', 't1:reply', 't2:message', 't2:reply', 't3:message', 't3:reply'])
  assert.equal(after[2].pending, false)
})

test('a reply that did not finish is never an answer, and offers Retry to its author only once', () => {
  const failed = { id: 't1:reply', turn_id: 't1', role: 'error', complete: false, content: 'Half of the answer that was being', can_retry: true }
  assert.deepEqual(view(failed), { kind: 'not-finished', words: '', retry: true, retried: false })
  assert.equal(view({ ...failed, can_retry: false }).retry, false)
  assert.equal(view({ ...failed, retried_by: 't9' }).kind, 'retried')
  // an assistant message that is not marked complete is not shown as an answer either
  assert.equal(view({ id: 'x', role: 'assistant', complete: false, content: 'half' }).kind, 'not-finished')
  const stopped = { id: 't2:message', turn_id: 't2', role: 'user', content: 'hello', state: 'stopped', can_retry: true }
  const shown = lines([stopped])
  assert.deepEqual(shown.map(l => l.kind), ['message', 'not-finished'])
  assert.equal(shown[1].retry, true)
  const answers = lines([...turn(1), stopped, failed]).filter(l => l.kind === 'answer')
  assert.deepEqual(answers.map(l => l.words), ['reply 1'], 'only the finished reply is an answer')
})

test('streamed text is dropped when the stream ends with an error', () => {
  let s = streamedReply(null, { type: 'text', text: 'The week went well in the first' })
  s = streamedReply(s, { type: 'text', text: ' half' })
  assert.equal(s.text, 'The week went well in the first half')
  const failed = streamedReply(s, { type: 'error', message: 'did not finish' })
  assert.deepEqual([failed.text, failed.done, failed.failed], ['', false, true])
  const done = streamedReply(s, { type: 'done', result: { reply: 'The week went well.' } })
  assert.deepEqual([done.text, done.done], ['The week went well.', true])
})

test('the words of the screen come from the words files, and Hebrew is right to left', () => {
  const keys = words => Object.keys(words).filter(k => k.startsWith('history.')).map(k => k.slice('history.'.length))
  const waiting = new Set(WAITING_FOR_THE_LANGUAGE_SYSTEM.filter(k => k.startsWith('history.')).map(k => k.slice('history.'.length)))
  assert.deepEqual(keys(he).sort(), keys(en).filter(k => !waiting.has(k)).sort())
  assert.equal(t('title', {}, 'en'), en['history.title'])
  assert.equal(dirOf('he'), 'rtl')
  assert.equal(dirOf('en'), 'ltr')
  assert.equal(t('messages', { count: 12 }, 'he'), '12 הודעות')
  assert.equal(t('kinds.test:chat', {}, 'en'), '')
  assert.equal(t('kinds.report', {}, 'he'), 'דוח')
  assert.equal(t('nothing.like.this', {}, 'he'), 'nothing.like.this')
  for (const value of keys(en).map(k => t(k, {}, 'en')).concat(keys(he).map(k => t(k, {}, 'he')))) {
    assert.doesNotMatch(value, new RegExp('[' + String.fromCharCode(0x2013, 0x2014) + ']'), 'plain hyphens only')
  }
})

test('a reply the AI provider paused shows its plain sentence, not "did not finish" (owner feedback item 48)', () => {
  const v = view({ role: 'error', complete: false, failure_code: 'provider_paused', can_retry: true,
    content: 'The AI provider has paused requests for a while; Kalmex can answer again in about 2 minutes.' })
  assert.equal(v.kind, 'not-finished')
  assert.equal(v.paused, true)
  assert.match(v.words, /paused requests/)
})

test('a saved model allowance refusal reaches History as a code', () => {
  const [line] = lines([{ id: 'turn:error', role: 'error', failure_code: 'model_not_allowed',
    content: 'model_not_allowed', can_retry: true }])
  assert.equal(line.kind, 'not-finished')
  assert.equal(line.failureCode, 'model_not_allowed')
  assert.equal(line.words, '')
})

test('a chat nobody wrote in is told from one that has words', () => {
  const at = '2026-12-24T18:00:00+00:00', later = '2026-12-24T18:05:00+00:00'
  assert.equal(neverUsed({ title: 'New chat', title_custom: false, started_at: at, last_message_at: at }), true)
  assert.equal(neverUsed({ title: 'New chat', title_custom: false, started_at: at, last_message_at: later }), false)   // its words were forgotten
  assert.equal(neverUsed({ title: 'New chat', title_custom: true, started_at: at, last_message_at: at }), false)       // somebody named it so
  assert.equal(neverUsed({ title: 'good morning', title_custom: false, started_at: at, last_message_at: at }), false)
  assert.equal(neverUsed({ title: 'New chat' }), false)
})
