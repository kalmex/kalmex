// The orb log-in and the entrance sequence with no account and no backend, for filming and for
// checking by eye in the dev server. Not part of the build.
//
//   http://localhost:5173/entrance-test.html                 the log-in; type anything and press Log in
//   ...?lang=he                                                  in Hebrew (right to left)
//   ...?auto=1                                                   types a sample address and password and logs in by itself
//   ...?view=main                                                starts straight on the entrance into the main view
//   ...?view=main&entrance=0                                     the main view as it is after the entrance
//   ...?at=/signup                                             another page a person sees before signing in
//   ...?clean=1                                                  hides the "press any key to skip" line (for filming)
//
// Keys (outside a text field): R replays everything from the log-in, E replays the entrance only.
// A password of "wrong" is refused, to film the orb's refusal.
//
// Everything on screen is the real code: the log-in screen (shell/screens/Login.jsx), the route guards, the
// HUD (hud/HudScreen.jsx) and its entrance. Only the services are stand-ins: a sign-in client that accepts
// any address, and a backend that answers from memory (a business and an empty chat).
import { StrictMode, Suspense, lazy, useEffect, useMemo, useState } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource/michroma/400.css'
import '@fontsource/sora/200.css'
import '@fontsource/sora/300.css'
import '@fontsource/sora/400.css'
import '@fontsource/sora/500.css'
import '@fontsource/sora/600.css'
import '@fontsource/heebo/hebrew-300.css'
import '@fontsource/heebo/hebrew-400.css'
import '@fontsource/heebo/hebrew-500.css'
import '@fontsource/heebo/hebrew-600.css'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import { MemoryRouter, Navigate, Route, Routes, useNavigate } from 'react-router-dom'
import { Places } from '../src/shell/places/Places.jsx'
import { useTranslation } from 'react-i18next'
import { KalmexProvider, StageBackground, useKalmex } from '@kalmex/ui/react'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import { AuthProvider, useAuth } from '../src/shell/auth/AuthProvider.jsx'
import { WorkspaceContext } from '../src/shell/workspace/WorkspaceProvider.jsx'
import { createSettingsClient } from '../src/shell/workspace/settingsClient.js'
import { createAppFormats } from '../src/shell/i18n/format.js'
import { GuestOnly, RequireAuth } from '../src/shell/routes/guards.jsx'
import Login from '../src/shell/screens/Login.jsx'
import SignUp from '../src/shell/screens/SignUp.jsx'
import CheckEmail from '../src/shell/screens/CheckEmail.jsx'
import ConfirmEmail from '../src/shell/screens/ConfirmEmail.jsx'
import ResetRequest from '../src/shell/screens/ResetRequest.jsx'
import ResetNew from '../src/shell/screens/ResetNew.jsx'
import { setFlagFetcher } from '../src/lib/flags.js'
import { armEntrance } from '../src/hud/entrance/entrance.js'

const params = new URLSearchParams(window.location.search)
const AUTO = params.get('auto') === '1'
initI18n({ withTest: true })
if (params.get('clean') === '1') document.documentElement.setAttribute('data-preview-clean', '')

// the HUD's code starts loading at once, so the hand-over never waits on it
const hudModule = import('../src/hud/HudScreen.jsx')
const HudScreen = lazy(() => hudModule)

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const THREAD = '00000000-0000-4000-8000-000000000112'

/** A sign-in client that signs anyone in (the password "wrong" is refused). */
function previewAuth() {
  let session = null
  const listeners = new Set()
  const tell = (event) => { for (const fn of [...listeners]) fn(session, event) }
  const ok = async () => ({ ok: true })
  const signInAs = (email) => {
    session = { access_token: 'preview', user: { id: 'preview-person', email, user_metadata: { name: 'Sam' } } }
    tell('SIGNED_IN')
  }
  return {
    kind: 'preview',
    initialStatus: () => 'loading',
    async getSession() { return { session } },
    onChange(fn) { listeners.add(fn); return () => listeners.delete(fn) },
    async signIn({ email, password }) {
      await sleep(900)
      if (password === 'wrong') return { ok: false, error: { code: 'wrong_password', detail: '' } }
      signInAs(email)
      return { ok: true }
    },
    signInAs,
    async sendSignInLink() { await sleep(600); return { ok: true } },
    resendConfirmation: ok, signUp: ok, confirmEmail: ok, requestReset: ok, openResetLink: ok, setNewPassword: ok, signInWith: ok, signOutEverywhere: ok,
    async providers() { return { google: false, apple: false } },
    async user() { return session && session.user },
    twoStep: { level: ok, enrollCode: ok, confirmCode: ok, addPasskey: ok, usePasskey: ok, remove: ok, passkeysWork: () => false },
    async signOut() { session = null; tell('SIGNED_OUT'); return { ok: true } },
    async accessToken() { return session ? 'preview' : null },
    async refresh() { return null },
  }
}

/** A backend that answers from memory: an open business and an empty chat. */
function previewBackend() {
  async function request(path) {
    const p = String(path).split('?')[0]
    await sleep(p.startsWith('/history') || p.startsWith('/brain') ? 380 : 120)
    if (p === '/history/resume') return json({ thread: { id: THREAD } })
    if (p === `/history/threads/${THREAD}`) return json({ id: THREAD, title: '', can_write: true })
    if (p === `/history/threads/${THREAD}/messages`) return json({ messages: [] })
    if (p === '/system-check/run') {
      const repairs = { ai_keys: 'keys', brain: 'models', jobs: 'models', connections: 'connections',
        spending: 'usage', database: 'service', worker: 'background', backup: 'backups', update: 'update' }
      return json(Object.entries(repairs).map(([key, action]) => ({ key, action,
        state: params.has('pending') ? 'unknown' : key === (params.get('failed') || 'worker') ? 'failed' : 'ok' })))
    }
    if (p === '/flags') return json({ flags: {} })
    return json({})
  }
  return {
    base: 'http://preview.invalid',
    request,
    async json(path, init) {
      const r = await request(path, init)
      const data = await r.json().catch(() => null)
      if (!r.ok) throw Object.assign(new Error(`The request failed (${r.status}).`), { status: r.status })
      return data
    },
    async socket() { throw new Error('no sockets in the preview') },
    on() { return () => {} },
  }
}

const auth = previewAuth()
const backend = previewBackend()
setFlagFetcher((path, init) => backend.request(path, init))

function Kit({ children }) {
  const { user } = useAuth()
  const { t, i18n } = useTranslation()
  const messages = useMemo(() => kitMessages(t), [t, i18n.language]) // eslint-disable-line react-hooks/exhaustive-deps
  return <KalmexProvider person={user ? user.id : 'anon'} messages={messages}><LanguageToKit />{children}</KalmexProvider>
}
function LanguageToKit() {
  const { i18n } = useTranslation()
  const { prefs, setPrefs } = useKalmex()
  useEffect(() => { if (prefs && prefs.lang !== i18n.language) setPrefs({ lang: i18n.language, dir: 'auto' }) }, [prefs, i18n.language, setPrefs])
  return null
}

function Workspace({ children }) {
  const { user } = useAuth()
  const { i18n } = useTranslation()
  const value = useMemo(() => {
    const workspace = user ? { id: 'preview-business', name: 'Preview Studio', role: 'owner', ownerName: 'Sam', empty: true, country: 'US', currency: 'USD' } : null
    return {
      status: user ? 'ready' : 'idle', detail: '', offline: false, workspace, workspaces: workspace ? [workspace] : [],
      formats: createAppFormats({ language: i18n.language, country: 'US', currency: 'USD' }), backend, client: { async deleted() { return [] } }, settings: createSettingsClient({ backend }),
      switching: null, ready: true, retry() {}, async openBusiness() {}, async createBusiness() {},
    }
  }, [user, i18n.language])
  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>
}

// types into a kit field the way a person does, so the orb answers each keystroke
async function typeInto(name, text) {
  const el = document.querySelector(`input[name="${name}"]`)
  if (!el) return
  el.focus()
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set
  for (const ch of text) {
    set.call(el, el.value + ch)
    el.dispatchEvent(new Event('input', { bubbles: true }))
    await sleep(55 + Math.random() * 45)
  }
}
let autoRound = 0
async function autoLogIn() {
  const round = ++autoRound            // strict mode runs the effect twice: only the last run types
  await sleep(1400)
  if (round !== autoRound) return
  await typeInto('email', 'you@business.example')
  await sleep(350)
  await typeInto('password', 'a strong passphrase')
  await sleep(500)
  const form = document.querySelector('[data-orb-gate] form')
  if (form) form.requestSubmit()
}

function LoginPage() {
  useEffect(() => { if (AUTO) autoLogIn(); return () => { autoRound++ } }, [])
  return <><StageBackground /><GuestOnly><Login /></GuestOnly></>
}

function Keys({ onEntrance }) {
  const navigate = useNavigate()
  useEffect(() => {
    const onKey = (e) => {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return
      if (/^(INPUT|TEXTAREA|SELECT)$/.test((e.target && e.target.tagName) || '') || (e.target && e.target.isContentEditable)) return
      const k = e.key.toLowerCase()
      if (k === 'r') { auth.signOut(); navigate('/login', { replace: true }) }
      if (k === 'e') onEntrance()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [navigate, onEntrance])
  return null
}

function Preview() {
  const [round, setRound] = useState(0)
  const replayEntrance = () => {
    if (!auth.signInAs) return
    armEntrance()
    auth.getSession().then(({ session }) => { if (!session) auth.signInAs('you@business.example') })
    setRound((n) => n + 1)
  }
  return (
    <MemoryRouter initialEntries={[params.get('view') === 'main' ? '/' : params.get('at') || '/login']}>
      <Keys onEntrance={replayEntrance} />
      <Places scope="person:business"><Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/signup" element={<SignUp />} />
        <Route path="/check-email" element={<CheckEmail />} />
        <Route path="/confirm" element={<ConfirmEmail />} />
        <Route path="/reset" element={<ResetRequest />} />
        <Route path="/reset/new" element={<ResetNew />} />
        <Route path="/" element={<RequireAuth><Suspense fallback={null}><HudScreen key={round} /></Suspense></RequireAuth>} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes></Places>
    </MemoryRouter>
  )
}

if (params.get('view') === 'main') { if (params.get('entrance') !== '0') armEntrance(); auth.signInAs('you@business.example') }

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <AuthProvider client={auth}><Kit><Workspace><Preview /></Workspace></Kit></AuthProvider>
  </StrictMode>
)
document.body.dataset.fixture = 'ready'
