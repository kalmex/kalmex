// Settings > Speed and cost (B5 P4b): what each figure's cell says, the target colours and the ranges, as pure
// functions (CONTRACT 18.45 M3: a missing or held-back figure is never drawn as 0).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { STATS, figureText, targetState, statsRange } from './brainStatsKeys.js'

const words = (key) => ({ small: 'Too few to show', noData: 'No data yet' })[key]
const format = (value) => new Intl.NumberFormat('en', { maximumFractionDigits: 6 }).format(value)

test('a missing or held-back figure says "No data yet", never 0', () => {
  const row = { count: 11, small: false, first_words_ms_p50: null, usd_total: null, failed_share: 0 }
  assert.equal(figureText(row, 'first_words_ms_p50', words, format), 'No data yet')
  assert.equal(figureText(row, 'usd_total', words, format), 'No data yet')
  assert.equal(figureText(row, 'begin_ms_p90', words, format), 'No data yet')      // absent key
  assert.equal(figureText(undefined, 'count', words, format), 'No data yet')         // no row at all
  assert.equal(figureText(row, 'failed_share', words, format), '0')                  // measured zero stays 0
  assert.equal(figureText(row, 'count', words, format), '11')
})

test('a small cell shows only its count and cost', () => {
  const row = { count: 2, small: true, usd_total: 0.125, first_words_ms_p50: 700 }
  assert.equal(figureText(row, 'first_words_ms_p50', words, format), 'Too few to show')
  assert.equal(figureText(row, 'count', words, format), '2')
  assert.equal(figureText(row, 'usd_total', words, format), '0.125')
})

test('targets: met at or below, missed above, nothing without a value or a target', () => {
  assert.equal(targetState(1000, 1000), 'met')
  assert.equal(targetState(1001, 1000), 'missed')
  assert.equal(targetState(null, 1000), undefined)
  assert.equal(targetState(0, undefined), undefined)
})

test('ranges are local days of the business zone', () => {
  const now = new Date('2026-11-10T11:00:00Z')                      // the 11th in UTC+14
  assert.deepEqual(statsRange(1, 'Pacific/Kiritimati', now), { from: '2026-11-11', to: '2026-11-11' })
  assert.deepEqual(statsRange(7, 'UTC', now), { from: '2026-11-04', to: '2026-11-10' })
  assert.deepEqual(statsRange(30, undefined, now), { from: '2026-10-12', to: '2026-11-10' })
})

test('the page reads the frontend copy of the figure list, never a backend file', () => {
  const page = readFileSync(fileURLToPath(new URL('./BrainStats.jsx', import.meta.url)), 'utf8')
  assert.doesNotMatch(page, /backend\//)
  assert.match(page, /from '\.\/brainStatsKeys\.js'/)
  assert.equal(STATS.keys.length, 37)
})
