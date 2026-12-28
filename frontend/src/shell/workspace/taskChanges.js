import { useCallback, useMemo, useRef, useState } from 'react'

const body = (method, value) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) })
export const taskPath = id => '/tasks/' + encodeURIComponent(id)

/**
 * The tasks as the person sees them: what the server holds, and on top of it the presses that are still on their way.
 * Every press is shown at once and sent in the order it was made. One that is not saved falls away, so the old value is
 * back by itself, and `failed` names its task until the next press.
 */
export function useTaskChanges(backend) {
  const [held, setHeld] = useState(null)
  const [pressed, setPressed] = useState([])
  const [failed, setFailed] = useState(null)
  const [entry, setEntry] = useState(null)              // what became of a changed task's place in the calendar: { id, state, at, name, link }
  const line = useRef(Promise.resolve())

  /** One after the other: what is asked here is asked when everything before it has its answer. */
  const queue = useCallback(ask => {
    const answer = line.current.then(ask)
    line.current = answer.catch(() => {})
    return answer
  }, [])
  const put = useCallback(task => setHeld(rows => [...(rows || []).filter(row => row.id !== task.id), task]), [])
  /** -> the server's answer, or false when it was not saved. */
  const change = useCallback((id, values) => {
    const press = { id, values }
    setFailed(null)
    setPressed(now => [...now, press])
    return queue(async () => {
      let saved = false
      try {
        const got = await backend.json(taskPath(id), body('PATCH', values))
        if (got?.task?.id !== id) throw new Error()
        put(got.task)
        if (got.calendar) setEntry({ id, ...got.calendar })
        saved = got
      } catch { setFailed(id) }
      setPressed(now => now.filter(one => one !== press))
      return saved
    })
  }, [backend, put, queue])
  const add = useCallback(values => queue(async () => {
    const got = await backend.json('/tasks', body('POST', values))
    if (!got?.task?.id) throw new Error()
    put(got.task)
    return got.task
  }), [backend, put, queue])
  /** Its entry in the calendar goes too. -> what became of it. */
  const remove = useCallback(id => queue(async () => {
    const got = await backend.json(taskPath(id), body('DELETE', { confirm: true }))
    if (got?.task?.id !== id) throw new Error()
    setHeld(rows => rows.filter(row => row.id !== id))
    return got.calendar || null
  }), [backend, queue])
  /** Its entry in the calendar: `on` puts in exactly what stands on the screen (`account`: which of the person's own
   *  calendars), or brings along the one that is there; else it is taken out. */
  const place = useCallback((task, on, account) => queue(async () => {
    const got = await backend.json(`/tasks/${encodeURIComponent(task.id)}/calendar`, on
      ? body('POST', { title: task.title, due_date: task.due_date, due_time: task.due_time?.slice(0, 5) || null, ...(account && { account }) }) : { method: 'DELETE' })
    if (['on', 'off'].includes(got.state)) setHeld(rows => rows.map(row => row.id === task.id ? { ...row, calendar: got.state === 'on' ? 'on' : undefined } : row))
    return got
  }), [backend, queue])

  const tasks = useMemo(() => held?.map(task => pressed.reduce((row, press) => press.id === row.id ? { ...row, ...press.values } : row, task)),
    [held, pressed])
  return { tasks, setTasks: setHeld, change, add, remove, place, failed, entry, waiting: pressed.length > 0 }
}
