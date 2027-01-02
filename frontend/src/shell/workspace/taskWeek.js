import { formatDate, weekStartDay } from '../../lib/format.js'

// Work with calendar days, never instants at the person's midnight.
export function shiftDay(day, offset) {
  const date = new Date(day)
  date.setUTCDate(date.getUTCDate() + offset)
  return date.toISOString().slice(0, 10)
}

/** The day before its month in every language: "27 Dec". */
export const dayMonth = day => Number(day.slice(8)) + ' ' + formatDate(day, { style: 'month' })

/** The seven days the window of a task offers: from today on, and the task's own day always among them. */
export function nearDays(today, own) {
  const days = Array.from({ length: 7 }, (_, i) => shiftDay(today, i))
  if (!own || days.includes(own)) return days
  return own < today ? [own, ...days.slice(0, 6)] : [...days.slice(0, 6), own]
}

/** The twelve hours it offers. */
export const HOURS = Array.from({ length: 12 }, (_, i) => String(i + 8).padStart(2, '0'))

/** A task whose day has passed and that is not done. */
export const isLate = (task, today) => !!task.due_date && task.due_date < today && task.status !== 'done'

export function taskWeek(tasks, anchor) {
  const offset = (new Date(anchor).getUTCDay() - weekStartDay() + 7) % 7
  const days = Array.from({ length: 7 }, (_, i) => shiftDay(anchor, i - offset))
  const undated = [], dated = [], slots = new Map()
  for (const task of tasks) {
    if (task.status === 'dismissed') continue             // removed from the list: kept only for Undo
    if (!task.due_date) undated.push(task)
    else if (days.includes(task.due_date)) {
      dated.push(task)
      const time = task.due_time?.slice(0, 5) || ''
      if (!slots.has(time)) slots.set(time, new Map())
      const row = slots.get(time)
      if (!row.has(task.due_date)) row.set(task.due_date, [])
      row.get(task.due_date).push(task)
    }
  }
  return { days, undated, dated, rows: [...slots.keys()].sort().map(time => ({ time, cells: slots.get(time) })) }
}
