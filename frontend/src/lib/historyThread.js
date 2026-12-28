// Chat history: the pure logic behind the history screen, shared with the HUD chat
// mode. No network and no React here, so every rule is tested on its own (historyThread.test.mjs).
//
// - Pages arrive newest first; older pages are put in front. A message id appears once, however the
//   pages overlap or repeat, and the order is the stored order.
// - A reply that did not finish is never shown as an answer: it is the plain reason and, for its
//   author, a Retry. Text streamed before a failure is dropped, not kept as a half answer.
// - The words of the screen live in the words files (history.* keys, shell/i18n/history.js); Hebrew turns the
//   screen right to left.

import { historyLanguages, historyText } from '../shell/i18n/history.js'
import { formatMoneyByKind, formatDateTime } from './format.js'

const RTL = new Set(['he', 'iw', 'ar', 'fa', 'ur', 'yi'])

export function langOf(value) {
  const base = String(value || 'en').toLowerCase().split(/[-_]/)[0]
  return historyLanguages.includes(base) ? base : 'en'
}

export function dirOf(lang) {
  return RTL.has(String(lang || '').toLowerCase().split(/[-_]/)[0]) ? 'rtl' : 'ltr'
}

// t('messages', { count: 3 }, 'he') - unknown keys fall back to English, then to the key.
export function t(key, vars = {}, lang = 'en') {
  const text = historyText(key, langOf(lang)) ?? (key.startsWith('kinds.') ? '' : key)
  return String(text).replace(/\{(\w+)\}/g, (m, k) => (vars[k] == null ? m : String(vars[k])))
}

// A chat without a title of its own yet is stored as 'New chat' (the database's placeholder): it shows in
// the screen's language (the stored value is matched as it is, never drawn).
export function titleOf(title, lang = 'en') {
  return ownTitle(title) || t('untitled', {}, lang)
}

/** The title a chat was given ('' for none yet): someone's data, drawn by the chat title part (ChatTitle.jsx). */
export function ownTitle(title) {
  const s = String(title || '').trim()
  return !s || s === 'New chat' ? '' : s
}

// One time and one money format for the whole app (lib/format.js): the business's time zone, the person's
// language. `lang` stays in the signatures for the callers; the shell sets the language for lib/format.js.
export function formatWhen(value) {
  return value ? formatDateTime(value) : ''
}

/** The cost of a reply (providers bill in US dollars: the column is estimated_cost_usd). */
export function formatCost(usd) {
  return formatMoneyByKind('cost', Number(usd || 0), 'USD')
}

// ------------------------------------------------------------------ pages of a thread

// The messages of the screen after an OLDER page arrived: older ones in front, each id once.
export function mergeOlder(current = [], olderPage = []) {
  const seen = new Set(current.map(m => m.id))
  const older = olderPage.filter(m => !seen.has(m.id))
  return [...older, ...current]
}

// The messages after the NEWEST page was read again (a refresh, or a reply that finished): messages
// already on screen are replaced by their newer state, new ones are added at the end.
export function mergeNewest(current = [], newestPage = []) {
  const fresh = new Map(newestPage.map(m => [m.id, m]))
  const kept = current.map(m => fresh.get(m.id) || m)
  const known = new Set(kept.map(m => m.id))
  // a reply that finished replaces nothing: it is new, placed right after its message
  const out = [...kept]
  for (const m of newestPage) {
    if (known.has(m.id)) continue
    const at = out.findIndex(x => x.turn_id === m.turn_id && x.role === 'user')
    if (at >= 0 && m.role !== 'user') out.splice(at + 1, 0, m)
    else out.push(m)
    known.add(m.id)
  }
  return out
}

// What one message shows. kind: 'message' (the person's words), 'answer' (a finished reply),
// 'writing' (a reply on its way), 'not-finished' (a reply that did not finish; retry for its author),
// 'retried' (it was answered again later).
export function view(message) {
  if (message.role === 'user') {
    if (message.state === 'stopped') {
      return { kind: 'not-finished', words: message.content, retry: !!message.can_retry && !message.retried_by,
               retried: !!message.retried_by }
    }
    return { kind: message.pending ? 'writing' : 'message', words: message.content }
  }
  if (message.role === 'assistant' && message.complete === true) return { kind: 'answer', words: message.content }
  // anything else from Kalmex is not an answer: never show its text as one; the one exception is the plain
  // sentence that the AI provider paused requests (it says when Kalmex can answer again)
  const paused = message.failure_code === 'provider_paused'
  return { kind: message.retried_by ? 'retried' : 'not-finished', words: paused ? message.content || '' : '',
           retry: !!message.can_retry && !message.retried_by, retried: !!message.retried_by, ...(paused ? { paused } : {}) }
}

// Lines to render for a page of messages: a user message, then its reply state.
export function lines(messages = []) {
  const out = []
  for (const m of messages) {
    const v = view(m)
    if (m.role === 'user') {
      out.push({ id: m.id, turn: m.turn_id, who: m.mine ? 'you' : 'someone', kind: 'message', words: m.content, at: m.created_at })
      if (v.kind === 'writing') out.push({ id: m.id + ':writing', turn: m.turn_id, who: 'kalmex', kind: 'writing' })
      if (v.kind === 'not-finished') out.push({ id: m.id + ':stopped', turn: m.turn_id, who: 'kalmex', kind: 'not-finished', retry: v.retry, retried: v.retried })
    } else {
      out.push({ id: m.id, turn: m.turn_id, who: 'kalmex', kind: v.kind, words: v.words, ...(v.paused ? { paused: true } : {}),
                 ...(m.failure_code === 'model_not_allowed' ? { failureCode: m.failure_code } : {}),
                 retry: v.retry, retried: v.retried,
                 model: m.model, cost: m.cost_usd, at: m.created_at })
    }
  }
  return out
}

// While a reply streams, its text is shown as "writing"; when the stream ends with an error, the
// streamed text is dropped (a half answer is never kept as complete).
export function streamedReply(state, event) {
  const now = state || { text: '', done: false, failed: false }
  if (!event) return now
  if (event.type === 'text') return { ...now, text: now.text + (event.text || '') }
  if (event.type === 'done') return { text: event.result?.reply ?? now.text, done: true, failed: false }
  if (event.type === 'error') return { text: '', done: false, failed: true, reason: event.message || '' }
  return now
}

// A new message id for a retry (the server ties the old message to it, once).
export function newId() {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID()
  const hex = () => Math.floor(Math.random() * 16).toString(16)
  return 'xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx'.replace(/x/g, hex)
}

/** A chat somebody opened and never wrote in: every press on New chat makes one, and no list has to show it. */
export const neverUsed = th => !th.title_custom && th.title === 'New chat' && !!th.started_at && th.started_at === th.last_message_at
