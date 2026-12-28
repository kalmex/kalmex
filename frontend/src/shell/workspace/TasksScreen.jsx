import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Cluster, Note, StageBackground, Window } from '@kalmex/ui/react'
import { localDay, localeSettings, subscribeLocale, wallClock } from '../../lib/format.js'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { shiftDay, taskWeek } from './taskWeek.js'
import { PHONE } from '../phone.js'
import { NewTask, TaskDetail } from './TaskDetail.jsx'
import { useLive } from '../../live/useLive.js'
import { useTaskChanges } from './taskChanges.js'
import { WeekBar, WeekView } from './WeekView.jsx'
import './tasks.css'

const phone = () => matchMedia(PHONE).matches
function subscribeWidth(fn) {
  const media = matchMedia(PHONE)
  media.addEventListener('change', fn)
  return () => media.removeEventListener('change', fn)
}

function Week({ backend, taskId, editDate, onBack, onClose, onConnections, covered }) {
  const { t } = useTranslation()
  useSyncExternalStore(subscribeLocale, localeSettings)
  const narrow = useSyncExternalStore(subscribeWidth, phone)
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 30000)
    return () => clearInterval(timer)
  }, [])
  const today = localDay(now)
  const work = useTaskChanges(backend)
  const { tasks, setTasks } = work
  const [anchor, setAnchor] = useState(today)
  const [selected, setSelected] = useState(null)       // the open window: { id } of a task, or { start } of a new one
  const [highlight, setHighlight] = useState(taskId)
  const [attempt, setAttempt] = useState(0)
  const [failed, setFailed] = useState(false)
  const opened = useRef(false)
  useEffect(() => {
    let active = true
    setFailed(false)
    async function load() {
      const list = []
      let path = '/tasks'
      while (active && path) {
        const page = await backend.json(path)
        list.push(...page.tasks)
        path = page.next ? '/tasks?after=' + encodeURIComponent(page.next) : null
      }
      return list
    }
    load().then(list => {
      if (!active) return
      const target = list.find(task => task.id === taskId)
      if (!opened.current && target) {
        if (target.due_date) setAnchor(target.due_date)
        if (editDate) setSelected({ id: target.id })
      }
      opened.current = true
      setTasks(list)
    }).catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [backend, taskId, editDate, attempt, setTasks])
  // an entry in the calendar that has not come along yet does so without anybody here: the week looks again until it has
  const late = tasks?.some(task => ['behind', 'asked'].includes(task.calendar))
  useEffect(() => {
    if (!late) return
    const timer = setInterval(() => setAttempt(now => now + 1), 20000)
    return () => clearInterval(timer)
  }, [late])
  useLive(['actions.done'], () => { if (!failed) setAttempt(now => now + 1) })          // a task from the chat stands here at once
  const frame = { id: 'tasks', title: t('ws.tasks.title'), onBack, onClose, 'data-phone': narrow || undefined }
  if (failed) return <Window {...frame}><Cluster><Note>{t('ws.tasks.loadError')}</Note>
    <Button compact onClick={() => setAttempt(attempt + 1)}>{t('ws.gate.retry')}</Button></Cluster></Window>
  if (!tasks) return <Window {...frame}><Note>{t('ws.tasks.loading')}</Note></Window>
  /** The week goes where the task goes. */
  function show(row) {
    setHighlight(row.id)
    if (row.due_date) setAnchor(row.due_date)
  }
  const watched = { ...work, change: (id, values) => { show({ id, ...values }); return work.change(id, values) } }
  // dropped on another day or hour: saved like any press; the window opens only to say what did not go along
  async function move(task, to) {
    if (to.due_date === task.due_date && (to.due_time || '') === (task.due_time?.slice(0, 5) || '')) return
    const saved = await watched.change(task.id, to)
    if (!saved || saved.calendar && (saved.calendar.state !== 'on' || saved.calendar.name)) setSelected(now => now || { id: task.id })
  }
  function navigate(direction) {
    setAnchor(direction ? shiftDay(anchor, direction * (narrow ? 1 : 7)) : today)
    setHighlight(null)
  }
  const shown = { week: taskWeek(tasks, anchor), narrow, today, anchor, select: setSelected, move }
  const open = selected?.id && tasks.find(task => task.id === selected.id)
  const common = { today, backend, work: watched, close: () => setSelected(null) }
  return <>
    <Window {...frame} tools={<WeekBar {...shown} navigate={navigate} />}>
      <WeekView {...shown} clock={wallClock(now)} highlight={highlight}
        missing={highlight && !tasks.some(task => task.id === highlight && task.status !== 'dismissed')} />
    </Window>
    {!covered && open && <TaskDetail key={open.id} {...common} task={open} onConnections={onConnections && (() => onConnections(open.id))} />}
    {selected?.start && <NewTask {...common} start={selected.start} added={task => { show(task); setSelected(null) }} />}
  </>
}

/** onConnections(id): the way to Connections from the window of a task; covered: that window is open over the page. */
export function TasksScreen({ taskId, editDate, onBack, onClose, onConnections, covered }) {
  const { backend, workspace } = useWorkspace()
  return <><StageBackground /><main data-week-page="">
    <Week key={[workspace.id, taskId, editDate].join(':')} backend={backend} taskId={taskId} editDate={editDate}
      onBack={onBack} onClose={onClose} covered={covered} onConnections={!workspace.role || workspace.role === 'owner' ? onConnections : null} />
  </main></>
}
