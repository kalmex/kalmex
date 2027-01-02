import { useLayoutEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, Icon, IconButton, Label, Note } from '@kalmex/ui/react'
import { formatDate } from '../../lib/format.js'
import { dayMonth, isLate } from './taskWeek.js'

const hours = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, '0') + ':00')

// a week reads as one range: "20 - 26 Dec", "27 Dec - 2 Jan"
function weekRange(first, last) {
  if (first.slice(0, 7) === last.slice(0, 7)) return Number(first.slice(8)) + ' - ' + dayMonth(last)
  const year = first.slice(0, 4) === last.slice(0, 4) ? '' : ' ' + first.slice(0, 4)
  return dayMonth(first) + year + ' - ' + dayMonth(last)
}

/** The window's one top row: the week (a phone: the day), the way to another one, the count and New task. */
export function WeekBar({ week, narrow, today, anchor, navigate, select }) {
  const { t } = useTranslation()
  const last = narrow ? anchor : week.days[6]
  const range = narrow ? formatDate(anchor, { style: 'weekday' }) + ' ' + dayMonth(anchor) : weekRange(week.days[0], last)
  const count = week.dated.length
  const late = week.dated.filter(task => isLate(task, today)).length
  return <>
    <strong data-week-range="" aria-live="polite" aria-current={narrow && today === anchor ? 'date' : undefined}>
      <Data of="business">{range} <small>{last.slice(0, 4)}</small></Data></strong>
    <div data-week-nav="">
      <IconButton flat label={t(narrow ? 'ws.tasks.previousDay' : 'ws.tasks.previous')} icon="previous" onClick={() => navigate(-1)} />
      <Button flat compact variant="ghost" onClick={() => navigate(0)}>{t('ws.tasks.today')}</Button>
      <IconButton flat label={t(narrow ? 'ws.tasks.nextDay' : 'ws.tasks.next')} icon="next" onClick={() => navigate(1)} />
    </div>
    <span data-week-count="">
      {!count ? t('ws.tasks.empty') : t(week.days.includes(today) ? 'ws.tasks.weekCount' : 'ws.tasks.otherWeek', { count })}
      {!!late && <> - <b>{t('ws.tasks.overdue', { count: late })}</b></>}
    </span>
    <Button compact variant="main" icon="plus" onClick={() => select({ start: { due_date: anchor } })}>{t('ws.tasks.add')}</Button>
  </>
}

export function WeekView({ week, narrow, today, clock, anchor, highlight, select, move, missing }) {
  const { t } = useTranslation()
  const grid = useRef(null)
  const drag = useRef(null)
  const days = narrow ? [anchor] : week.days
  const start = days[0]
  const slots = new Map()
  for (const { time, cells } of week.rows) {
    for (const day of days) {
      if (!cells.has(day)) continue
      const key = day + time.slice(0, 2)
      if (!slots.has(key)) slots.set(key, [])
      slots.get(key).push(...cells.get(day))
    }
  }
  const here = days.includes(today)
  // the time of now takes the place of an hour it would lie on
  const covered = hour => here && (clock.minute < 18 ? hour === clock.hour : clock.minute > 42 && hour === clock.hour + 1)
  useLayoutEffect(() => {
    const root = grid.current
    // the working day first; a marked task outside it moves the hours no further than it needs
    root.querySelector('[data-hour="08:00"]').scrollIntoView({ block: 'start', inline: 'nearest' })
    root.querySelector('[data-highlighted]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [start, highlight])
  function tile(task) {
    const done = task.status === 'done'
    const late = isLate(task, today)
    const time = task.due_time?.slice(0, 5)
    const state = done ? t('ws.tasks.status.done') : late ? t('ws.tasks.late') : ''
    return <div key={task.id} draggable data-highlighted={task.id === highlight || undefined}
      data-complete={done || undefined} data-late={late || undefined}
      onDragStart={event => {
        drag.current = task
        event.dataTransfer.effectAllowed = 'move'
        event.dataTransfer.setData('application/x-kalmex-task', task.id)
      }} onDragEnd={() => { drag.current = null }}>
      <Button flat compact data-task-id={task.id} data-line-data="model" title={task.title}
        aria-label={[state, time, task.title, task.calendar === 'behind' && t('ws.tasks.behind')].filter(Boolean).join(' ')} onClick={() => select({ id: task.id })}>
        <i data-task-ring="" aria-hidden="true" />
        <span data-task-text="">
          {/* the row already says a full hour */}
          {time && !time.endsWith(':00') && <><Data of="business">{time}</Data> </>}
          <Data of="model">{task.title}</Data>
        </span>
        {task.calendar === 'behind' && <span data-task-behind="" title={t('ws.tasks.behind')}><Icon name="clock" /></span>}
      </Button>
    </div>
  }
  function slot(day, time) {
    const tasks = slots.get(day + time.slice(0, 2))
    const current = day === today && time === hours[clock.hour]
    const destination = { due_date: day, due_time: time || null }
    return <div key={day} data-task-slot={day} data-today={day === today || undefined}
      onDragOver={event => { if (drag.current) event.preventDefault() }}
      onDrop={event => {
        if (!drag.current) return
        event.preventDefault()
        move(drag.current, destination)
      }}>
      {current && <i data-now="" />}
      <Button flat compact variant="ghost" data-add-slot="" icon="plus" tabIndex={-1}
        aria-label={t('ws.tasks.addAt', { day: formatDate(day), time: time || t('ws.tasks.noTime') })}
        onClick={() => select({ start: destination })} />
      {tasks?.map(tile)}
    </div>
  }
  return <section data-testid="tasks-screen" ref={grid}>
    {missing && <Note>{t('ws.tasks.missing')}</Note>}
    {!!week.undated.length && <div data-undated="">
      <Label>{t('ws.tasks.noDate')}</Label>
      {week.undated.map(tile)}
    </div>}
    {narrow && !slots.size && <Note>{t('ws.tasks.emptyDay')}</Note>}
    <div data-week-heading="">
      <span />
      {days.map(day => <div key={day} data-task-day={day} data-past={day < today || undefined} aria-current={day === today ? 'date' : undefined}>
        <Label>{day === today ? t('ws.tasks.today') : <Data of="business">{formatDate(day, { style: 'weekday' })}</Data>}</Label>
        <strong><Data of="business">{Number(day.slice(-2))}</Data></strong>
      </div>)}
    </div>
    <div data-anytime=""><span>{t('ws.tasks.noTime')}</span>{days.map(day => slot(day, ''))}</div>
    <div data-task-scroll="" tabIndex={0}
      onKeyDown={event => {
        const area = event.currentTarget
        const rows = [...area.querySelectorAll('[data-hour]')]
        const cell = event.target.closest('[data-task-slot]')
        let next
        if (!cell && event.key === 'Enter') {
          const first = rows.find(row => row.getBoundingClientRect().bottom > area.getBoundingClientRect().top + 10)
          next = first?.querySelector('[data-task-slot]')
        } else if (cell && event.key.startsWith('Arrow')) {
          const index = rows.indexOf(cell.parentElement)
          const column = days.indexOf(cell.dataset.taskSlot)
          const row = index + Number(event.key === 'ArrowDown') - Number(event.key === 'ArrowUp')
          const day = column + Number(event.key === 'ArrowRight') - Number(event.key === 'ArrowLeft')
          next = rows[row]?.querySelectorAll('[data-task-slot]')[day]
        }
        if (next) {
          event.preventDefault()
          const button = next.querySelector('[data-task-id]') || next.querySelector('[data-add-slot]')
          button.focus()
        }
      }}>
      {hours.map((time, hour) => <div data-hour={time} key={time}
        style={here && hour === clock.hour ? { '--minute': clock.minute / 60 } : undefined /* k-guard: allow, the minute of the hour is a place, not a style */}>
        <span data-hour-label="">
          {!covered(hour) && <Data of="business">{time}</Data>}
          {here && hour === clock.hour && <Data of="business" data-now-time="">{time.slice(0, 3) + String(clock.minute).padStart(2, '0')}</Data>}
        </span>
        {days.map(day => slot(day, time))}
      </div>)}
    </div>
  </section>
}
