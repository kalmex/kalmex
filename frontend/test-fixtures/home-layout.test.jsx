import { createRoot } from 'react-dom/client'
import History from '../src/shell/screens/History.jsx'
import { createBackend } from '../src/shell/backend/backendClient.js'
import { BrowserRouter, Routes, Route, MemoryRouter } from 'react-router-dom'
import { KalmexProvider } from '@kalmex/ui/react'
import '@fontsource/sora/300.css'
import '@fontsource/sora/400.css'
import '@fontsource/sora/500.css'
import '@fontsource/sora/600.css'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import HudScreen from '../src/hud/HudScreen.jsx'
import PhoneChat from '../src/shell/workspace/PhoneChat.jsx'
import { AuthProvider } from '../src/shell/auth/AuthProvider.jsx'
import { WorkspaceContext } from '../src/shell/workspace/WorkspaceProvider.jsx'
import { WorkRecordProvider } from '../src/hud/work/workRecord.js'
import WebUpdate from '../src/hud/WebUpdate.jsx'
import { ChatKeep } from '../src/hud/chat2/chatKeep.js'
import { Places, usePlaces } from '../src/shell/places/Places.jsx'
import { TasksScreen } from '../src/shell/workspace/TasksScreen.jsx'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import { setWorkspace, setWorkspacePerson, subscribeWorkspace } from '../src/lib/workspace.js'
import { backendOf } from './chat-backend.mjs'
import { PictureProvider } from '../src/hud/chat2/UserPicture.jsx'

const i18n = initI18n({ language: 'en' })
const user = { id: 'p1' }
const auth = { getSession: async () => ({ session: { user } }), onChange: () => () => {} }
const workspace = { id: 'w1', name: 'Corner Bakery', ownerName: 'Casey', role: 'owner' }
setWorkspacePerson(user.id)
setWorkspace(workspace)
localStorage.setItem('kalmex.hud.waves', '0')

const format = (options) => new Intl.DateTimeFormat('en-US', { ...options, timeZone: 'UTC' }).format
const formats = {
  locale: 'en-US',
  time: format({ hour: 'numeric', minute: 'numeric' }),
  weekdayDate: format({ weekday: 'long', month: 'long', day: 'numeric' }),
}
let elsewhere = 0                 // how many requests wait in other chats (`setup.elsewhere`)
const work = {
  waiting: async () => ({ count: elsewhere, rows: Array.from({ length: elsewhere }, (_, i) => ({ id: 'r' + i, chat_id: 'other' })) }),
  items: async () => ({
    running: 1, items: [{
      work_item_id: 'w1', job: 'j1', state: 'running', title: 'Review winter opening hours',
      chat: 'c1', request: 'q1', can_stop: true, cost_usd: 0.12, created: '2026-01-01T08:00:00Z',
    }],
  }),
}
/** The task week as the app routes it; `window.__open` opens a place the way a row of the home does. */
function Tasks() {
  const { onBack, onClose } = usePlaces()
  return <TasksScreen onBack={onBack} onClose={onClose} />
}
function Opener() {
  window.__open = usePlaces().open
  return null
}
const root = createRoot(document.getElementById('root'))
let version = 0

// Real desktop and phone screens, with only the signed-in workspace and backend responses supplied by the fixture.
let unsubscribePerson
window.__show = ({ phone, chat, frames, setup }) => {
  // A lazy import can initialize the empty browser session after the fixture signs in.
  unsubscribePerson?.()
  elsewhere = setup?.elsewhere || 0
  if (setup?.sources || setup?.profile) {
    setWorkspacePerson(user.id)
    unsubscribePerson = subscribeWorkspace(state => { if (!state.personId) setWorkspacePerson(user.id) })
  }
  const value = { workspace, workspaces: [workspace], ready: true, formats, backend: backendOf({ frames, setup }),
    client: { deleted: async () => [] }, settings: { preferences: async () => ({ layout: { welcome: { seen: 1 } } }) } }
  if (setup?.fresh) {
    const { json, request } = value.backend
    const empty = backendOf({ frames: [] })
    value.backend.json = async (path, init) => {
      if (path === '/brain/v2/chats') return { conversation_id: 'fresh' }
      if (path === '/history/resume?compact=true') return { thread: { id: 'c1', can_write: true,
        context: { percent: 43, used_tokens: 4300, budget_tokens: 10000 } } }
      return json(path, init)
    }
    value.backend.request = (path, init) => {
      if (path.startsWith('/models?')) return Promise.resolve(Response.json(setup.view))
      return path.includes('/fresh/') ? empty.request(path, init) : request(path, init)
    }
  }
  if (setup?.ai) {
    const { json } = value.backend
    value.backend.json = (path, init) => path === '/ai/state' ? Promise.resolve(setup.ai) : json(path, init)
  }
  if (setup?.history) {
    const local = createBackend({ base: location.origin })
    const { json, request } = value.backend
    value.backend.json = (path, init) => path.startsWith('/history/threads') || path.startsWith('/history/results') || path === '/chats/trash'
      ? local.json(path, init) : json(path, init)
    if (setup.tasks) {
      const read = value.backend.json
      value.backend.json = (path, init) => path === '/tasks' ? { tasks: setup.tasks } : read(path, init)
    }
    window.sentMessages = []
    value.backend.request = (path, init) => {
      if (path.endsWith('/requests')) window.sentMessages.push({ path, body: JSON.parse(init.body) })
      return request(path, init)
    }
  }
  const screen = phone ? <PhoneChat /> : <HudScreen chat={chat || !!setup?.history} />
  let profileClient
  if (setup?.profile) {
    setWorkspace(workspace)
    profileClient = createBackend({ base: location.origin, auth: { accessToken: async () => 'fixture' } })
    value.settings.settings = async () => ({ can_change: true })
    value.settings.connections = async () => ({})
  }
  root.render(
    <KalmexProvider key={++version} person={user.id} messages={kitMessages(i18n.t.bind(i18n))}>
      <AuthProvider client={auth}>
        <WorkspaceContext.Provider value={value}>
          <WorkRecordProvider client={work}>
            <ChatKeep scope="p1:w1">
              {setup?.build && <WebUpdate scope="p1:w1" build={setup.build} />}
              <PictureProvider backend={profileClient} person={user.id} workspace={profileClient && workspace.id}>
              {setup?.history ? <BrowserRouter><Places scope="p1:w1"><Opener /><Routes>
                <Route path="/tasks" element={<Tasks />} />
                <Route path="/history" element={<History />} />
                <Route path="/chat" element={screen} />
              </Routes></Places></BrowserRouter> : <MemoryRouter><Places scope="p1:w1"><Routes>
                <Route path="/" element={screen} />
                <Route path="/chat" element={<HudScreen chat />} />
              </Routes></Places></MemoryRouter>}
              </PictureProvider>
            </ChatKeep>
          </WorkRecordProvider>
        </WorkspaceContext.Provider>
      </AuthProvider>
    </KalmexProvider>,
  )
}
document.body.dataset.fixture = 'ready'
