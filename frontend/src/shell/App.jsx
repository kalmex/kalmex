// The Kalmex web app shell: sign-in, the workspace and the routes between them.
//
//   /signup  /check-email  /confirm   create a workspace and confirm the email
//   /login   /reset  /reset/new       log in, reset a forgotten password
// /auth/callback                     back from Google or Apple
// /not-me                            the "this was not me" link of a sign-in alert e-mail
//   /        /chat                    the workspace: the main screen (the orb), or the conversation; on a phone the command deck, or the chat
//   /deck                            the command deck (the numbers of the day): opened from the main screen's Overview panel and corner
// /history                         the chat history: chats and saved results
// /connections/return              back from a provider's sign-in: finish the connection
//
// Providers, outside in: the sign-in client, the kit (settings per person, toast, captions, language),
// the workspace (and its country's formats), the router.
import { lazy, Suspense, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { TasksScreen } from './workspace/TasksScreen.jsx'
import { BrowserRouter, Routes, Route, useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { KalmexProvider, useKalmex, StageBackground, WindowLayer } from '@kalmex/ui/react'
import { config } from './config.js'
import { PHONE } from './phone.js'
import { createAuthClient } from './auth/authClient.js'
import { backendBaseFrom, createBackend } from './backend/backendClient.js'
// an outdated app sees "please update" first; flags read through the shell's backend
import WebUpdate from '../hud/WebUpdate.jsx'
import VersionGate from '../components/release/VersionGate.jsx'
import { setFlagFetcher } from '../lib/flags.js'
import { serverAnswers } from '../lib/serverReach.js'
import { AuthProvider, useAuth } from './auth/AuthProvider.jsx'
import { WorkspaceProvider, useWorkspace } from './workspace/WorkspaceProvider.jsx'
// what a person is doing in the chat, outside both layouts; a small module, no HUD code
import { ChatKeep } from '../hud/chat2/chatKeep.js'
import { WorkspaceGate } from './workspace/WorkspaceGate.jsx'
import { WorkspaceWindows } from './workspace/WorkspaceWindows.jsx'
import { useFlag } from '../hooks/useFlag.js'
import { Places, usePlaces } from './places/Places.jsx'
import DeckScreen from './deck/DeckScreen.jsx'
import ConnectionReturn from './workspace/ConnectionReturn.jsx'
import { kitMessages } from './i18n/index.js'
import { RequireAuth, GuestOnly } from './routes/guards.jsx'
import { KitStage, Loading, useOnline } from './ui/pieces.jsx'
import { ErrorBoundary, NotConfigured, NotFound } from './screens/misc.jsx'
import SignUp from './screens/SignUp.jsx'
import CheckEmail from './screens/CheckEmail.jsx'
import ConfirmEmail from './screens/ConfirmEmail.jsx'
import Login from './screens/Login.jsx'
import ResetRequest from './screens/ResetRequest.jsx'
import ResetNew from './screens/ResetNew.jsx'
import { AuthCallback, NotMe } from './screens/SocialSignIn.jsx'

// The HUD (orb, waves, three.js) loads only once someone is signed in, so the sign-in pages stay light.
const HudScreen = lazy(() => import('../hud/HudScreen.jsx'))
// the chat history, opened from the Businesses window
const History = lazy(() => import('./screens/History.jsx'))
const Recovery = lazy(() => import('./screens/Recovery.jsx'))
// the phone's chat screen: the chat fills the screen, no orb
const PhoneChat = lazy(() => import('./workspace/PhoneChat.jsx'))

const auth = createAuthClient({ url: config.authUrl, key: config.authKey, backendUrl: backendBaseFrom(config.backendWs) })
// every backend request names the person (token) and the open business
const backend = createBackend({ auth, base: backendBaseFrom(config.backendWs) })
// useFlag() and <Flagged> (hooks/useFlag.js, components/release/Flagged.jsx) work in every shell screen
setFlagFetcher((path, init) => backend.request(path, init))

/** The kit for the signed-in person, speaking the app's language. */
function Kit({ children }) {
  const { user } = useAuth()
  const { t, i18n } = useTranslation()
  const messages = useMemo(() => kitMessages(t), [t, i18n.language]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <KalmexProvider person={user ? user.id : 'anon'} messages={messages}>
      <LanguageToKit />
      <OnlineNotice />
      {children}
    </KalmexProvider>
  )
}

/** The kit sets the page language and direction (right to left mirrors everything) from the person's
 *  settings; the page title comes from the translation file too. */
function LanguageToKit() {
  const { t, i18n } = useTranslation()
  const { prefs, setPrefs } = useKalmex()
  useEffect(() => {
    if (prefs && prefs.lang !== i18n.language) setPrefs({ lang: i18n.language, dir: 'auto' })
  }, [prefs, i18n.language, setPrefs])
  useEffect(() => { document.title = t('app.name') }, [t, i18n.language])
  return null
}

// the sign-in screens: their forms say "you are offline" themselves when a step cannot go through
const SIGN_IN_PATHS = ['/signup', '/check-email', '/login', '/reset', '/reset/new', '/confirm', '/auth/callback', '/not-me']

/** Going offline or coming back is said once, as a notice; forms keep what was typed either way. On the
 *  sign-in screens the form's own message is enough, so going offline is not said twice there. A Kalmex on this
 *  computer goes on without the internet: then there is nothing to say. */
function OnlineNotice() {
  const online = useOnline()
  const { toast } = useKalmex()
  const { t } = useTranslation()
  const told = useRef(false)   // offline was said: only then is coming back worth saying
  useEffect(() => {
    if (online) {
      if (told.current) toast(t('app.online'))
      told.current = false
      return undefined
    }
    let over = false
    serverAnswers(backend).then(answers => {
      if (over || answers) return
      told.current = true
      if (!SIGN_IN_PATHS.includes(window.location.pathname.replace(/\/+$/, '') || '/')) toast(t('app.offline'))
    })
    return () => { over = true }
  }, [online]) // eslint-disable-line react-hooks/exhaustive-deps
  return null
}

const subscribeWidth = (fn) => { const m = matchMedia(PHONE); m.addEventListener('change', fn); return () => m.removeEventListener('change', fn) }
const isPhone = () => matchMedia(PHONE).matches

/** The task week. Connections opens over it from the window of a task, and Back finds that window again. */
function TaskRoute() {
  const { search } = useLocation()
  const { place, open, rename, onBack, onClose } = usePlaces()
  const connections = useFlag('connections')
  const params = new URLSearchParams(search)
  const covered = place?.name === 'connections'
  // the page first takes the address of the open task, then Connections opens over it, so the way back leads to that task
  const [leaving, setLeaving] = useState(null)
  const connect = id => { rename('/tasks?' + new URLSearchParams({ task: id, edit: '1' })); setLeaving(id) }
  const arrived = leaving && params.get('task') === leaving && params.has('edit')
  useEffect(() => {
    if (!arrived) return
    setLeaving(null)
    open('connections')
  }, [arrived, open])
  return <>
    <TasksScreen taskId={params.get('task')} editDate={params.has('edit')} covered={covered}
      onBack={onBack} onClose={onClose} onConnections={connections.on ? connect : null} />
    {covered && <WindowLayer><WorkspaceWindows connectionsOn={connections.on} /></WindowLayer>}
  </>
}

/** The workspace: the HUD (orb) on a computer, at / and /chat alike so the orb stays mounted between them; the command
 *  deck at /deck on a computer. A phone has no orb home: its / and /deck are the command deck, its /chat the phone chat. */
function Workspace({ chat = false, deck = false }) {
  const phone = useSyncExternalStore(subscribeWidth, isPhone)
  if (deck || (phone && !chat)) return <DeckScreen computer={!phone} landing={phone && !deck} />
  return (
    <Suspense fallback={<Loading />}>{phone ? <PhoneChat /> : <HudScreen chat={chat} />}</Suspense>
  )
}

/** The person and the open business: what is kept for one never shows in another. */
function useScope() {
  const { user } = useAuth()
  const { workspace } = useWorkspace()
  return `${user?.id || ''}:${workspace?.id || ''}`
}

/** The chat's one store of what the person is doing in it (the words typed, the result open, the place read, the open
 *  model menu; hud/chat2/chatKeep.js), above the routes and both layouts: the HUD and the phone page, which the app
 *  swaps at the phone switch (PHONE, on either axis), read and write the same store. One
 *  per person and business: another person or business starts empty. */
function ChatKeepScope({ children }) {
  const scope = useScope()
  return <ChatKeep scope={scope}><WebUpdate scope={scope} />{children}</ChatKeep>
}

/** The path of opened places (places/Places.jsx) of this person in this business, over every page and window. */
function PlacesScope({ children }) {
  return <Places scope={useScope()}>{children}</Places>
}

export default function App() {
  return <VersionGate><Shell /></VersionGate>
}

function Shell() {
  if (!config.authReady) return <NotConfigured />
  return (
    <ErrorBoundary>
      <AuthProvider client={auth}>
        <Kit>
          <WorkspaceProvider backend={backend}>
            <ChatKeepScope>
              <BrowserRouter>
                <PlacesScope><ErrorBoundary>
                  <Routes>
                    <Route element={<KitStage />}>
                      <Route path="/signup" element={<GuestOnly><SignUp /></GuestOnly>} />
                      <Route path="/check-email" element={<GuestOnly><CheckEmail /></GuestOnly>} />
                      <Route path="/login" element={<GuestOnly><Login /></GuestOnly>} />
                      <Route path="/reset" element={<ResetRequest />} />
                      <Route path="/confirm" element={<ConfirmEmail />} />
                      <Route path="/reset/new" element={<ResetNew />} />
                      <Route path="/auth/callback" element={<AuthCallback />} />
                      <Route path="/not-me" element={<NotMe />} />
                      <Route path="*" element={<NotFound />} />
                    </Route>
                    <Route path="/" element={<RequireAuth><WorkspaceGate><Workspace /></WorkspaceGate></RequireAuth>} />
                    <Route path="/chat" element={<RequireAuth><WorkspaceGate><Workspace chat /></WorkspaceGate></RequireAuth>} />
                    <Route path="/tasks" element={<RequireAuth><WorkspaceGate><TaskRoute /></WorkspaceGate></RequireAuth>} />
                    <Route path="/deck" element={<RequireAuth><WorkspaceGate><Workspace deck /></WorkspaceGate></RequireAuth>} />
                    <Route path="/history" element={<RequireAuth><WorkspaceGate><Suspense fallback={<Loading />}><History /></Suspense></WorkspaceGate></RequireAuth>} />
                    <Route element={<KitStage />}>
                      <Route path="/recovery" element={<RequireAuth><WorkspaceGate><Suspense fallback={<Loading />}><Recovery /></Suspense></WorkspaceGate></RequireAuth>} />
                      <Route path="/connections/return" element={<RequireAuth><WorkspaceGate><ConnectionReturn /></WorkspaceGate></RequireAuth>} />
                    </Route>
                  </Routes>
                </ErrorBoundary></PlacesScope>
              </BrowserRouter>
            </ChatKeepScope>
          </WorkspaceProvider>
        </Kit>
      </AuthProvider>
    </ErrorBoundary>
  )
}
