import test from 'node:test'
import assert from 'node:assert/strict'
import { setLocaleSettings, resetLocale } from '../../lib/format.js'
import { isLate, shiftDay, taskWeek } from './taskWeek.js'

for (const [country, week_start, first, last] of [
  ['IL', 'sunday', '2026-12-27', '2027-01-02'],
  ['FR', 'monday', '2026-12-28', '2027-01-03'],
]) {
  test(country + ' business week puts the saved task on Monday and keeps both boundaries', t => {
    t.after(resetLocale)
    setLocaleSettings({ country, week_start })
    const saved = { id: 1, due_date: '2026-12-28', due_time: null }
    const early = { due_date: first, due_time: '08:30' }
    const late = { due_date: last, due_time: '15:00' }
    const undated = { id: 2, due_date: null }
    const tasks = [late, saved, early, undated, { due_date: shiftDay(first, -1) }, { due_date: shiftDay(last, 1) }]
    const { days, rows } = taskWeek(tasks, saved.due_date)
    assert.equal(days.length, 7)
    assert.equal(days[0], first)
    assert.equal(days[6], last)
    assert.deepEqual(taskWeek(tasks, last).days, days)
    assert.deepEqual(rows.map(row => row.time), ['', '08:30', '15:00'])
    assert.deepEqual([...rows[0].cells], [['2026-12-28', [saved]]])
    assert.deepEqual(rows[1].cells.get(first), [early])
    assert.deepEqual(rows[2].cells.get(last), [late])
    for (const week of [-1, 0, 1]) assert.deepEqual(taskWeek(tasks, shiftDay(first, 7 * week)).undated, [undated])
  })
}

test('a task removed from the list stands nowhere in the week', () => {
  const gone = [{ due_date: null, status: 'dismissed' }, { due_date: '2026-12-28', due_time: '09:00', status: 'dismissed' }]
  const week = taskWeek([...gone, { due_date: null, status: 'proposed' }], '2026-12-28')
  assert.equal(week.undated.length, 1)
  assert.equal(week.rows.length, 0)
})

test('overdue is a day that has passed and is not done; the count of a week leaves out the tasks without a day', () => {
  const today = '2026-12-24'
  assert.equal(isLate({ due_date: '2026-12-23', status: 'proposed' }, today), true)
  assert.equal(isLate({ due_date: '2026-12-23', status: 'done' }, today), false)
  assert.equal(isLate({ due_date: today, due_time: '00:00', status: 'proposed' }, today), false)
  assert.equal(isLate({ due_date: null, status: 'proposed' }, today), false)
  assert.equal(taskWeek([{ due_date: null }, { due_date: today }, { due_date: '2026-12-10' }], today).dated.length, 1)
})
