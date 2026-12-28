import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Dialog, Note } from '@kalmex/ui/react'
import { TaskDetail } from '../../shell/workspace/TaskDetail.jsx'
import { taskPath, useTaskChanges } from '../../shell/workspace/taskChanges.js'
import { usePlaces } from '../../shell/places/Places.jsx'
import { localDay } from '../../lib/format.js'
import { pressedInChat } from '../../lib/connectFromChat.js'

/** The window of a task that a chat made, over that chat. After a sign-in for the calendar it opens here again; nothing is
 *  put into a calendar without the press on its switch. */
export function TaskCalendar({ backend, cid, taskId, role, close }) {
  const { t } = useTranslation()
  const { open } = usePlaces()
  const work = useTaskChanges(backend)
  const { tasks, setTasks } = work
  const [missing, setMissing] = useState(false)
  useEffect(() => {
    let active = true
    backend.json(taskPath(taskId)).then(got => { if (active) setTasks([got.task]) }).catch(() => { if (active) setMissing(true) })
    return () => { active = false }
  }, [backend, taskId, setTasks])
  if (missing) return <Dialog id="task-detail" title={t('ws.tasks.title')} onClose={close}><Note>{t('ws.tasks.missing')}</Note></Dialog>
  if (!tasks?.length) return null
  const connect = () => { pressedInChat(cid, null, taskId); close(); open('connections') }
  return <TaskDetail task={tasks[0]} today={localDay()} {...{ backend, work, close }} onConnections={!role || role === 'owner' ? connect : null} />
}
