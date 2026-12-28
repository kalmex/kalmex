// The speed and cost page's closed figure list (Settings > Speed and cost): the keys in their order, the outcomes, the
// flows and the targets. The same table lives in the backend (backend/services/brain/data/stats_keys.json, which checks
// the database's answer against it); backend/tests/test_b5_p4b_stats_boundary.py keeps the two equal.
//
//   figureText(row, key, words, format)   what a figure's cell says: "Too few to show" for a small cell (count and
//                                         cost excepted), "No data yet" for a missing or held-back figure, else the number
//   targetState(value, target)            'met' | 'missed' | undefined (no target or no value)
//   statsRange(days, zone, now)           { from, to }: the last `days` local days of the business's zone

// STATS-START
export const STATS = {"keys": ["count", "first_words_ms_p50", "first_words_ms_p90", "complete_ms_p50", "complete_ms_p90", "composer_free_ms_p50", "composer_free_ms_p90", "auth_ms_p50", "auth_ms_p90", "begin_ms_p50", "begin_ms_p90", "snapshot_ms_p50", "snapshot_ms_p90", "prompt_ms_p50", "prompt_ms_p90", "pool_wait_ms_p50", "pool_wait_ms_p90", "model_start_ms_p50", "model_start_ms_p90", "first_token_ms_p50", "first_token_ms_p90", "outcome_ms_p50", "outcome_ms_p90", "stepped_rule_share", "stepped_unsure_share", "fallback_share", "lookup_share", "cold_share", "recall_skipped_share", "failed_share", "note_share", "work_done_ms_p50", "work_done_ms_p90", "work_stopped_share", "work_failed_share", "usd_total", "usd_mean"], "outcomes": ["all", "answer", "ask", "cannot", "control", "delegate", "think", "quick", "long"], "flows": ["new", "old"], "targets": {"first_words_ms_p50": 1000, "first_words_ms_p90": 1500, "complete_ms_p90": 3000, "composer_free_ms_p90": 300}};
// STATS-END

const ALWAYS = ['count', 'usd_total']

export function figureText(row, key, words, format) {
  if (row?.small && !ALWAYS.includes(key)) return words('small')
  const value = row?.[key]
  return typeof value === 'number' && Number.isFinite(value) ? format(value) : words('noData')
}

export function targetState(value, target) {
  if (target == null || typeof value !== 'number') return undefined
  return value <= target ? 'met' : 'missed'
}

export function statsRange(days, zone, now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: zone || 'UTC', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(now)
  const part = (name) => parts.find((p) => p.type === name).value
  const to = `${part('year')}-${part('month')}-${part('day')}`
  const start = new Date(`${to}T12:00:00Z`)
  start.setUTCDate(start.getUTCDate() - days + 1)
  return { from: start.toISOString().slice(0, 10), to }
}
