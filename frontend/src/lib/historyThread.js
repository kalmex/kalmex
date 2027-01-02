// Chat history: the pure logic behind the history screen, shared with the chats window. No network and no React
// here, so every rule is tested on its own (historyThread.test.mjs).
//
// - Pages arrive newest first; older pages are put in front. A message id appears once, however the
//   pages overlap or repeat, and the order is the stored order.
// - A reply that did not finish is never shown as an answer: it is the plain reason and, for its
//   author, a Retry.
import { formatMoneyByKind, formatDateTime } from './format.js'

/** A chat's title in words: a chat without one of its own yet is stored as 'New chat' (the database's placeholder). */
export function titleOf(t, title) {
  return ownTitle(title) || t('history.untitled')
}

/** The title a chat was given ('' for none yet): someone's data, drawn by the chat title part (ChatTitle.jsx). */
export function ownTitle(title) {
  const s = String(title || '').trim()
  return !s || s === 'New chat' ? '' : s
}

// One time and one money format for the whole app (lib/format.js), in the business's time zone.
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

/** A chat somebody opened and never wrote in: every press on New chat makes one, and no list has to show it. */
export const neverUsed = th => !th.title_custom && th.title === 'New chat' && !!th.started_at && th.started_at === th.last_message_at
