// The real task week over a backend that answers from memory, for src/shell/workspace/tasks.browser.test.mjs.
//   window.__show({ tasks, taskId, editDate, calendar, role })  draws the window afresh with these tasks and this calendar
//   window.calls                 every change the window asked the backend for: [method, path, body]
//   window.went                  'back', 'close' or 'connections <task>' when the window was left
import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'
import '@fontsource/michroma/400.css'
import '@fontsource/sora/300.css'
import '@fontsource/sora/400.css'
import '@fontsource/sora/500.css'
import '@fontsource/sora/600.css'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import { KalmexProvider } from '@kalmex/ui/react'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import { setLocaleSettings } from '../src/lib/format.js'
import { WorkspaceContext } from '../src/shell/workspace/WorkspaceProvider.jsx'
import { TasksScreen } from '../src/shell/workspace/TasksScreen.jsx'

const i18n = initI18n({ language: 'en' })
setLocaleSettings({ week_start: 'sunday', timezone: 'UTC' })

// The calendar of the person: `state`, where the entry stands (`at`), its name when that stayed behind, the hours that are
// taken, `accounts`, and `follow`: what a change of the task brings back instead of the entry going along.
const LINK = 'https://www.google.com/calendar/event?eid=one'
function backendOf(tasks, given) {
  let rows = tasks
  const calendar = window.__calendar = { state: 'off', at: null, taken: {}, follow: null, press: null, ...given }
  window.__refuse = null         // a RegExp: what fails ("PATCH /tasks/visit")
  window.__hold = null           // a promise the answers wait for
  const place = () => {
    const { state, at, name, behind, account, accounts, connect } = calendar
    const there = ['on', 'theirs'].includes(state)
    return { state, ...(there && { at, link: LINK }), ...(name && { name }), ...(behind && { behind }), ...(account && { account }), ...(accounts && { accounts }),
      ...(connect && { connect }), ...(state === 'left' && { link: LINK }) }
  }
  return { async json(path, { method = 'GET', body } = {}) {
    const change = body && JSON.parse(body)
    window[method === 'GET' ? 'reads' : 'calls'].push([method, path, change])
    if (window.__hold) await window.__hold
    if (window.__refuse?.test(method + ' ' + path)) throw new Error('refused')
    if (path.startsWith('/tasks/calendar?')) return { ...place(), taken: calendar.taken }
    const id = path.split('/')[2]
    const old = rows.find(row => row.id === id)
    if (path.endsWith('/calendar')) {
      if (calendar.press) return calendar.press
      if (method === 'DELETE' && calendar.state === 'on') Object.assign(calendar, { state: 'off', at: null })
      if (method === 'POST') Object.assign(calendar, { state: 'on', behind: false, name: null, at: { day: change.due_date, time: change.due_time }, ...(change.account && { account: change.account }) })
      const { accounts, ...got } = place()
      return got
    }
    if (method === 'GET') return old ? { task: old } : { tasks: rows, next: null }
    if (method === 'POST') {
      const task = { id: 'new', status: 'proposed', ...change }
      rows = [...rows, task]
      return { task }
    }
    const task = { ...old, ...(method === 'PATCH' && change) }
    rows = rows.filter(row => row.id !== id)
    if (method === 'DELETE') return { task, ...(old.calendar && { calendar: calendar.press || { state: 'off' } }) }
    rows.push(task)
    if (calendar.state !== 'on' || 'status' in change) return { task }
    if (calendar.follow) return { task: { ...task, calendar: 'behind' }, calendar: { ...calendar.follow } }
    if ('due_date' in change) calendar.at = { day: task.due_date, time: task.due_time }
    const { accounts, ...got } = place()
    return { task, calendar: got }
  } }
}

const root = createRoot(document.getElementById('root'))
let version = 0
window.__show = ({ tasks, taskId, editDate = false, calendar, role = 'owner' }) => {
  window.calls = []
  window.reads = []
  window.went = null
  // the window from before is gone when this returns
  flushSync(() => root.render(
    <KalmexProvider key={++version} person="p1" messages={kitMessages(i18n.t.bind(i18n))}>
      <WorkspaceContext.Provider value={{ workspace: { id: 'w1', name: 'Corner Bakery', role }, backend: backendOf(tasks, calendar) }}>
        <TasksScreen taskId={taskId} editDate={editDate} onConnections={id => { window.went = 'connections ' + id }}
          onBack={() => { window.went = 'back' }} onClose={() => { window.went = 'close' }} />
      </WorkspaceContext.Provider>
    </KalmexProvider>,
  ))
}
document.body.dataset.fixture = 'ready'
