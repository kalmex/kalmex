// The day as one line: which hours it spans, and where an entry stands on it. Plain minutes of the business's own day.
import { localDay, wallClock } from '../../lib/format.js'

const DAY = 24 * 60
const minuteOf = value => { const { hour, minute } = wallClock(value); return hour * 60 + minute }

/** The entries with an hour, in minutes of today; `whole`: the ones without an hour (they stand in the list only). */
export function dayEntries(day, now) {
  const today = localDay(now), minute = minuteOf(now)
  const timed = [], whole = []
  for (const item of day) {
    if (item.all_day) { whole.push({ ...item, past: item.done }); continue }
    const start = localDay(item.start) < today ? 0 : minuteOf(item.start)
    const end = !item.end ? null : localDay(item.end) > today ? DAY : minuteOf(item.end)
    timed.push({ ...item, start, end, at: item.start, past: item.done || (end ?? start) <= minute })
  }
  timed.sort((a, b) => a.start - b.start)
  return { timed, whole, minute }
}

/** The hours of the line: the working day, longer where an entry or the time of now needs it. */
export function dayHours(timed, minute) {
  const from = Math.min(8, Math.floor(minute / 60), ...timed.map(e => Math.floor(e.start / 60)))
  const to = Math.min(24, Math.max(18, Math.ceil(minute / 60), ...timed.map(e => Math.max(Math.ceil((e.end ?? 0) / 60), Math.ceil(e.start / 60) + 2))))
  const hours = to - from
  const step = hours <= 11 ? 1 : hours <= 18 ? 2 : 3
  const marks = []
  for (let hour = from; hour <= to; hour += step) {
    // the time of now takes the place of an hour it would lie on
    if (Math.abs(hour * 60 - minute) >= 2.8 * hours) marks.push(hour)
  }
  return { from, to, marks, place: value => (value / 60 - from) / hours }
}

/** The lane of every drawn entry, two at most: an entry that finds no room is in the list only (null).
 *  boxes: [{ start, end }] in pixels, in the order of the day */
export function lanes(boxes, gap = 2) {
  const ends = []
  return boxes.map(({ start, end }) => {
    const lane = [0, 1].find(i => ends[i] === undefined || ends[i] + gap <= start)
    if (lane === undefined) return null
    ends[lane] = end
    return lane
  })
}

/** Three rows for a phone: what comes next, filled up with what has just been. */
export function comingRows(timed, count = 3) {
  const first = timed.findIndex(e => !e.past)
  const start = Math.max(0, Math.min(first < 0 ? timed.length : first, timed.length - count))
  return timed.slice(start, start + count)
}
