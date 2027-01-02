import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, DayRow, Dialog, DocumentLink, Field, HourRow, QuietButton, Stack, SwitchRow, ValueLine, WindowFoot, useKalmex } from '@kalmex/ui/react'
import { formatDate } from '../../lib/format.js'
import { dayMonth, HOURS, nearDays } from './taskWeek.js'

const hourOf = task => task.due_time?.slice(0, 5) || null

/** "Sunday 27 Dec, 10:00". The year only where the day is not near. */
function whenOf(day, time, today, name = 'weekday_long') {
  const far = Math.abs(new Date(day) - new Date(today)) > 180 * 86400000
  return formatDate(day, { style: name }) + ' ' + dayMonth(day) + (far ? ' ' + day.slice(0, 4) : '') + (time ? ', ' + time : '')
}

/** Any day and any minute. What is typed is saved when it is whole and the hand rests; an emptied box when it is left. */
function Exact({ day, time, pick, done }) {
  const { t } = useTranslation()
  const [typed, setTyped] = useState({ day: day || '', time: time || '' })
  const rest = useRef(0)
  // a press in the rows below shows here too, and leaves the other box to the hand that is in it
  useEffect(() => setTyped(now => ({ ...now, day: day || '' })), [day])
  useEffect(() => setTyped(now => ({ ...now, time: time || '' })), [time])
  useEffect(() => () => clearTimeout(rest.current), [])
  function send(next, left) {
    clearTimeout(rest.current)
    if (next.day ? !/^20\d\d-/.test(next.day) : !left) return
    if (!next.time && time && !left) return
    if (next.day !== (day || '') || next.time !== (time || '')) pick({ due_date: next.day || null, due_time: next.day && next.time || null })
  }
  const field = (name, type, label, off) => <Field type={type} label={label} value={typed[name]} disabled={off} autoFocus={name === 'day'}
    onChange={event => {
      const next = { ...typed, [name]: event.target.value }
      setTyped(next)
      clearTimeout(rest.current)
      rest.current = setTimeout(() => send(next, false), 500)
    }}
    onBlur={event => { if (event.target.validity.badInput) setTyped({ ...typed, [name]: (name === 'day' ? day : time) || '' }); else send(typed, true) }}
    onKeyDown={event => { if (event.key === 'Enter' && !event.target.validity.badInput) { event.preventDefault(); send(typed, true); done() } }} />
  return (<>{field('day', 'date', t('ws.tasks.date'))}{field('time', 'time', t('ws.tasks.time'), !typed.day)}</>)
}

/** The day and the hour of a task: one press each, and the line above them for any other. */
function When({ day, time, today, days, taken, note, first, pick }) {
  const { t } = useTranslation()
  const [exact, setExact] = useState(false)
  const hour = time?.slice(0, 2)
  return <>
    <ValueLine label={t('ws.tasks.exact')} open={exact} onToggle={setExact} note={note} data-task-when=""
      value={day ? <Data of="business">{whenOf(day, time, today)}</Data> : t('ws.tasks.noDate')}>
      <Exact day={day} time={time} pick={pick} done={() => setExact(false)} />
    </ValueLine>
    <DayRow label={t('ws.tasks.day')} value={day} first={first} onPick={due_date => { if (due_date !== day) pick({ due_date, due_time: time }) }}
      days={days.map(value => ({ value, name: formatDate(value, { style: 'weekday' }), number: Number(value.slice(8)), label: whenOf(value, null, today), today: value === today }))} />
    <HourRow label={t('ws.tasks.hour')} value={hour} onPick={next => pick({ due_date: day || today, due_time: next && next + ':00' })}
      hours={HOURS.map(value => {
        const busy = !!taken?.[day]?.includes(Number(value))
        return { value, name: value, taken: busy, label: busy ? t('ws.tasks.hourTaken', { hour: value + ':00' }) : value + ':00' }
      })} />
  </>
}

/** The days stay where they are while the window is open; only a day that is not among them changes the row. */
function useDays(today, day) {
  const [days, setDays] = useState(() => nearDays(today, day))
  const next = day && !days.includes(day) ? nearDays(today, day) : days
  if (next !== days) setDays(next)
  return next
}

/** What the calendar says, read behind the open window: the hours that are taken and where the task's entry stands. Nothing
 *  waits for it, and without a calendar nothing is said. `said`: what became of the entry with the last change of the task;
 *  the answer to a press is newer than a read that began before it. */
function useCalendar(backend, days, id, said) {
  const [taken, setTaken] = useState({})
  const [entry, setEntry] = useState(said?.id === id && id ? said : null)
  const [look, setLook] = useState(0)
  const turn = useRef(0)
  const heard = useRef(said)
  const tell = got => {
    turn.current += 1
    setEntry(now => ({ ...got, link: got.link || now?.link, account: got.account || now?.account, accounts: now?.accounts }))
  }
  useEffect(() => {
    if (said === heard.current) return
    heard.current = said
    if (said?.id === id) tell(said)
  })
  const asked = days.join('&day=')
  useEffect(() => {
    let active = true
    const mine = turn.current
    backend.json('/tasks/calendar?day=' + asked + (id ? '&task=' + encodeURIComponent(id) : '')).then(got => {
      if (!active) return
      setTaken(now => ({ ...now, ...got.taken }))
      if (mine === turn.current) setEntry(got)
    }).catch(() => {})
    return () => { active = false }
  }, [backend, asked, id, look])
  // still on its way at Google: looked at again until it has an end
  const waiting = entry?.state === 'asked'
  useEffect(() => {
    if (!waiting) return
    const timer = setInterval(() => setLook(now => now + 1), 3000)
    return () => clearInterval(timer)
  }, [waiting])
  return { taken, entry, tell }
}

/** Whether the task stands in this person's calendar: as Google said, else as the list says. */
const inCalendar = (task, entry) => ['on', 'theirs', 'asked'].includes(entry?.state) || !['off', 'left', 'connect', 'none'].includes(entry?.state) && !!task.calendar

const SLOW = 8000       // ms a press may take before the row says that it is still being done

/** The task's place in the person's calendar: one switch, and beside it at most one short word, the way to the entry, or
 *  which of their calendars it is. What it says of the entry is what Google held when it was read. */
function CalendarRow({ task, today, work, entry, tell, onConnections }) {
  const { t } = useTranslation()
  const [going, setGoing] = useState(null)               // the way the switch goes while its answer is on the way
  const [slow, setSlow] = useState(false)
  const [word, setWord] = useState('')
  const [chosen, setChosen] = useState(null)
  const helped = useRef(false)
  const { state, at, name, link, accounts, kept } = entry || {}
  const on = going ?? inCalendar(task, entry)
  const account = !on && chosen || entry?.account
  const quiet = going === null && !work.waiting
  useEffect(() => {
    if (going === null) return setSlow(false)
    const timer = setTimeout(() => setSlow(true), SLOW)
    return () => clearTimeout(timer)
  }, [going])
  // an entry that stayed behind when Google did not answer is brought along now
  const behind = entry?.behind && state === 'on'
  useEffect(() => {
    if (!behind || helped.current) return
    helped.current = true
    work.place(task, true).then(tell).catch(() => {})
  }, [behind]) // eslint-disable-line react-hooks/exhaustive-deps
  async function press(next) {
    if (going !== null) return
    setWord('')
    if (next && (state === 'connect' || entry?.connect)) return onConnections()
    setGoing(next)
    try {
      const got = await work.place(task, next, next && accounts ? account : undefined)
      if (got.state === 'connect') onConnections()
      else if (['on', 'off', 'theirs', 'asked', 'left'].includes(got.state)) tell(got)
      else setWord({ not_done: next ? 'notAdded' : 'stillThere', none: 'not_allowed' }[got.state] || got.state)
    } catch { setWord(next ? 'notAdded' : 'stillThere') }
    setGoing(null)
  }
  const door = words => (link ? <DocumentLink href={link} data-testid="task-entry">{words}</DocumentLink> : words)
  const apart = on && quiet && at && (at.day !== task.due_date || at.time !== hourOf(task))
  const there = apart ? t('ws.tasks.there', { when: at.day === task.due_date && at.time || whenOf(at.day, at.time, today, 'weekday') })
    : on && quiet && name ? t('ws.tasks.there', { when: name }) : ''
  function beside() {
    if (slow || quiet && state === 'asked') return t('ws.tasks.entry.asked')
    if (!quiet) return ''
    if (word) return t(`ws.tasks.entry.${word}`)
    if (kept) return door(t('ws.tasks.entry.kept'))
    if (there) return door(there)
    if (on && state === 'not_done') return t('ws.tasks.entry.notMoved')
    if (on && ['unknown', 'held', 'not_allowed'].includes(state) && entry.id) return t(`ws.tasks.entry.${state}`)
    if (state === 'left') return door(t('ws.tasks.left'))
    if (accounts?.length > 1) {
      return on ? <span data-task-account=""><Data of="person">{account}</Data></span>
        : <QuietButton data-task-account="" title={t('ws.tasks.otherAccount', { account })}
          onClick={() => setChosen(accounts[(accounts.indexOf(account) + 1) % accounts.length])}><Data of="person">{account}</Data></QuietButton>
    }
    return ''
  }
  if (state === 'theirs' && going === null) {
    return <SwitchRow label={t('ws.tasks.inCalendar')} note={door(there || t('ws.tasks.openEntry'))} data-task-calendar="theirs" />
  }
  return <SwitchRow label={t('hud.tasks.addCalendar')} checked={on} disabled={!on && !task.due_date} onChange={press}
    data-task-calendar={on ? 'on' : 'off'} note={beside()} />
}

/** One task: its name, its day and hour, its place in the calendar, done and delete. Every press is saved at once. */
export function TaskDetail({ task, today, backend, work, close, onConnections }) {
  const { t } = useTranslation()
  const { toast } = useKalmex()
  const [ending, setEnding] = useState('')               // 'done' or 'delete' while it is on its way
  const [kept, setKept] = useState(false)
  const days = useDays(today, task.due_date)
  const { taken, entry, tell } = useCalendar(backend, days, task.id, work.entry)
  const change = values => { setKept(false); return work.change(task.id, values) }
  const done = task.status === 'done' && ending !== 'done'
  const listed = !!onConnections && inCalendar(task, entry)
  const both = listed && entry?.state !== 'theirs'       // what Kalmex can take out with it
  async function finish() {
    if (done) return change({ status: 'proposed' })
    setEnding('done')
    if (await change({ status: 'done' })) close()
    else setEnding('')
  }
  async function remove() {
    setEnding('delete')
    try {
      const left = await work.remove(task.id)
      if (listed && left?.state !== 'off') toast(t(left && !left.kept && !['theirs', 'left'].includes(left.state) ? 'ws.tasks.entryLater' : 'ws.tasks.entryStays'))
      close()
    } catch { setKept(true); setEnding('') }
  }
  return <Dialog id="task-detail" title={task.title} titleData="person" rename={{ label: t('ws.tasks.name'), maxLength: 200, onRename: title => change({ title }) }} onClose={close}>
    <Stack>
      <When first day={task.due_date} time={hourOf(task)} {...{ today, days, taken }} pick={change}
        note={kept ? t('ws.tasks.notDeleted') : work.failed === task.id ? t('ws.tasks.notSaved') : ''} />
      {onConnections && <CalendarRow {...{ task, today, work, entry, tell, onConnections }} />}
      <WindowFoot remove={{ label: t('ws.tasks.delete'), ask: t(both ? 'ws.tasks.askBoth' : 'ws.tasks.ask'), yes: t('ws.tasks.delete'), no: t('ws.tasks.keep'),
        onConfirm: remove, disabled: !!ending }}>
        <Button variant="main" icon={done ? undefined : 'check'} disabled={!!ending} onClick={finish}>{t(done ? 'ws.tasks.openAgain' : 'ws.tasks.markDone')}</Button>
      </WindowFoot>
    </Stack>
  </Dialog>
}

/** A new task: the same window, with its name as a field. */
export function NewTask({ start, today, backend, work, close, added }) {
  const { t } = useTranslation()
  const [title, setTitle] = useState('')
  const [when, setWhen] = useState({ due_date: start.due_date || null, due_time: start.due_time || null })
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const days = useDays(today, when.due_date)
  const { taken } = useCalendar(backend, days)
  async function put(event) {
    event?.preventDefault()
    if (busy || !title.trim()) return
    setBusy(true)
    setFailed(false)
    try { added(await work.add({ title: title.trim(), ...when })) } catch { setFailed(true); setBusy(false) }
  }
  return <Dialog id="task-detail" title={t('ws.tasks.add')} onClose={close}>
    <form onSubmit={put}><Stack>
      <Field label={t('ws.tasks.name')} placeholder={t('ws.tasks.name')} value={title} maxLength={200} data-focus-first="" onChange={event => setTitle(event.target.value)} />
      <When day={when.due_date} time={when.due_time} {...{ today, days, taken }} pick={setWhen} note={failed ? t('ws.tasks.notSaved') : ''} />
      <WindowFoot><Button variant="main" type="submit" icon="plus" disabled={busy || !title.trim()}>{t('ws.tasks.put')}</Button></WindowFoot>
    </Stack></form>
  </Dialog>
}
