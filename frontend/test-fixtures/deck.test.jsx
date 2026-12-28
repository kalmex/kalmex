// The real command deck over a backend that answers from memory, for src/shell/deck/deck.browser.test.mjs.
//   window.__show({ today, mails, phone, landing, ai, language, hold, keep })  draws the deck afresh; keep: with the last
//                                 numbers of the deck before it (it was closed and is opened again)
//   window.answers                { today, mails }: what the next read answers; an Error's name refuses it
//   window.release()              lets the answers held by `hold` go
//   window.calls                  every change the deck asked the backend for: [method, path]
//   window.went()                 the address the deck was left for, or the windows opened over it
import { flushSync } from 'react-dom'
import { createRoot } from 'react-dom/client'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import '@fontsource/michroma/400.css'
import '@fontsource/sora/200.css'
import '@fontsource/sora/300.css'
import '@fontsource/sora/400.css'
import '@fontsource/sora/500.css'
import '@fontsource/sora/600.css'
import '@fontsource/heebo/hebrew-400.css'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import { useEffect } from 'react'
import { KalmexProvider, useKalmex } from '@kalmex/ui/react'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import { setFlagFetcher } from '../src/lib/flags.js'
import { setLocaleSettings } from '../src/lib/format.js'
import { AuthProvider, useAuth } from '../src/shell/auth/AuthProvider.jsx'
import { WorkspaceContext } from '../src/shell/workspace/WorkspaceProvider.jsx'
import { Places, usePlaces } from '../src/shell/places/Places.jsx'
import DeckScreen from '../src/shell/deck/DeckScreen.jsx'

const i18n = initI18n({ language: 'en', withTest: true })
setLocaleSettings({ timezone: 'UTC' })
setFlagFetcher(async () => Response.json({ flags: { connections: 'on' } }))
const user = { id: 'p1' }
const auth = { getSession: async () => ({ session: { user } }), onChange: () => () => {} }
const workspace = { id: 'w1', name: 'Alder & Pike Metalworks', role: 'owner' }
// the windows over the deck are the real ones; what they read is never answered, so each stands as it opens
const silent = () => new Promise(() => {})
const answers = known => new Proxy(known, { get: (all, name) => all[name] || silent })
const settings = answers({ preferences: async () => ({ layout: { welcome: { seen: 1 } } }), savePreferences: async () => ({}) })
const client = answers({})

let gate = Promise.resolve()
window.release = () => {}
function newBackend(ai) {
  const read = async name => {
    await gate
    const answer = window.answers[name]
    if (typeof answer === 'string') throw Object.assign(new Error(answer), { code: answer })
    return structuredClone(answer)
  }
  return { base: '', async json(path, { method = 'GET' } = {}) {
    if (method !== 'GET') {
      window.calls.push([method, path])
      if (window.answers.refuse) throw Object.assign(new Error('refused'), { code: 'refused', status: window.answers.refuse })
      return path.endsWith('/draft') ? { chat_id: 'c1', request_id: 'r-' + path.split('/')[3] } : {}
    }
    if (path === '/deck/today') return read('today')
    if (path === '/deck/mails') return read('mails')
    if (path === '/ai/state') return ai || { state: 'works', can_add_key: true }
    return silent()
  }, request: silent }
}

function Watch() {
  const { path } = usePlaces(), { pathname, search } = useLocation()
  window.went = () => path.at(-1)?.name || pathname + search
  const { prefs, setPrefs } = useKalmex()          // as the app does it (App.jsx LanguageToKit)
  useEffect(() => { if (prefs && prefs.lang !== i18n.language) setPrefs({ lang: i18n.language, dir: 'auto' }) }, [prefs, setPrefs])
  return null
}

/** The app draws the deck for a signed-in person only (routes/guards.jsx). */
const SignedIn = ({ children }) => (useAuth().user ? children : null)

const root = createRoot(document.getElementById('root'))
let version = 0, backend
window.__show = async ({ today, mails, phone = false, landing = false, ai, language = 'en', hold = false, keep = false }) => {
  window.answers = { today, mails }
  window.calls = []
  gate = hold ? new Promise(resolve => { window.release = resolve }) : Promise.resolve()
  if (!keep || !backend) backend = newBackend(ai)
  await i18n.changeLanguage(language)
  const deck = <DeckScreen computer={!phone} landing={landing} />
  // drawn before the test goes on, so no press lands on the deck before this one
  flushSync(() => root.render(
    <KalmexProvider key={++version} person={user.id} messages={kitMessages(i18n.t.bind(i18n))}>
      <AuthProvider client={auth}>
        <WorkspaceContext.Provider value={{ workspace, workspaces: [workspace], ready: true, backend, settings, client, formats: answers({}) }}>
          <MemoryRouter initialEntries={[landing ? '/' : '/deck']}><Places scope="p1:w1"><Watch /><Routes>
            <Route path={landing ? '/' : '/deck'} element={<SignedIn>{deck}</SignedIn>} />
            <Route path="*" element={null} />
          </Routes></Places></MemoryRouter>
        </WorkspaceContext.Provider>
      </AuthProvider>
    </KalmexProvider>,
  ))
}
document.body.dataset.fixture = 'ready'
