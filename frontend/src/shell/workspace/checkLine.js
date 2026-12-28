// The check of a model on the person's own computer, as the screens say it (S10.33 E8): the time left from the cases so
// far (the server works it out), the one rule of when a finished check is still news, and the notice's words. Pure: the
// server's `check` piece of GET /ai/state (routers/ai_models.py _check_line) in, words keys and numbers out.

const SEEN_KEY = 'kalmex.check.seen'

/** The time left as a words key and its number: under a minute, else whole minutes rounded up. null: not known yet. */
export function leftWords(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return null
  if (seconds < 60) return { key: 'ws.ai.local.check.leftLess', params: {} }
  return { key: 'ws.ai.local.check.left', params: { minutes: Math.ceil(seconds / 60) } }
}

/** The share of the bar that is filled, 0 to 1. */
export const filled = (check) => (check && check.total ? Math.min(1, Math.max(0, (check.n || 0) / check.total)) : 0)

export const isOver = (check) => !!check && ['done', 'failed', 'stopped', 'interrupted'].includes(check.phase)

/** A finished (or interrupted) check is news until the person opened its result; a stopped one is not (they stopped it). */
export function unseen(check, seen) {
  return isOver(check) && check.phase !== 'stopped' && String(check.id || '') !== String(seen || '')
}

export function readSeen() { try { return localStorage.getItem(SEEN_KEY) || '' } catch { return '' } }
export function markSeen(check) { try { if (check && check.id != null) localStorage.setItem(SEEN_KEY, String(check.id)) } catch { /* the notice shows again: harmless */ } }

const SHOW_KEY = 'kalmex.check.show'
/** "Open result": the AI models window opens with the row of the model and its More part open, where the result is. */
export function askToShowResult() { try { sessionStorage.setItem(SHOW_KEY, '1') } catch { /* the window opens closed: harmless */ } }
export function takeShowResult() {
  try { const v = sessionStorage.getItem(SHOW_KEY) === '1'; sessionStorage.removeItem(SHOW_KEY); return v } catch { return false }
}

/** The words of the notice for a finished check: { key, params }. */
export function noticeWords(check) {
  if (check.phase === 'done') return { key: 'hud.ai.check.done', params: { labelled: check.labelled, of: check.of } }
  if (check.phase === 'interrupted') return { key: 'hud.ai.check.interrupted', params: {} }
  return { key: 'hud.ai.check.failed', params: {} }
}
