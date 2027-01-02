// What Settings > Speed and cost shows: its figures in their order, with the target of those that have one.
// backend/services/brain/stats.py holds the same names; backend/tests/test_speed_and_cost_page.py keeps the two equal.
export const FIGURES = Object.freeze({
  count: null, first_words_ms_p50: 1000, first_words_ms_p90: 1500, complete_ms_p50: null, complete_ms_p90: 3000,
  fallback_share: null, failed_share: null, note_share: null, usd_total: null, usd_mean: null
})
export const OUTCOMES = Object.freeze(['all', 'answer', 'ask'])

const ALWAYS = ['count', 'usd_total']

/** What a figure's cell says: "Too few to show" for a cell of one or two messages (its count and cost are shown), "No data yet" for a
 *  missing or held-back figure, else the number. */
export function figureText(row, key, words, format) {
  if (row?.small && !ALWAYS.includes(key)) return words('small')
  const value = row?.[key]
  return typeof value === 'number' && Number.isFinite(value) ? format(value) : words('noData')
}

/** 'met' or 'missed'; undefined without a target or a value. */
export function targetState(value, target) {
  if (target == null || typeof value !== 'number') return undefined
  return value <= target ? 'met' : 'missed'
}

/** { from, to }: the last `days` local days of the business's zone. */
export function statsRange(days, zone, now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: zone || 'UTC', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(now)
  const part = (name) => parts.find((p) => p.type === name).value
  const to = `${part('year')}-${part('month')}-${part('day')}`
  const start = new Date(`${to}T12:00:00Z`)
  start.setUTCDate(start.getUTCDate() - days + 1)
  return { from: start.toISOString().slice(0, 10), to }
}
