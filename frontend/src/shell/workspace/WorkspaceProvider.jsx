// Workspace context: the open business, the person's businesses, the formatters, and the backend client
// every screen talks through (it names this business on every request).
//   const { workspace, workspaces, status, formats, backend, client, settings, openBusiness, createBusiness } = useWorkspace()
//   formats.date(d), formats.time(d), formats.number(n), formats.money(n)
// Once the open business's settings are loaded (feature 1.3, build S08: GET /workspace/settings, held by
// lib/format.js), its times and amounts follow THEM: its time zone, currency and country, with the
// formatters' own look; `settings` is the client the Settings and My preferences windows use. Until then,
// and outside a business, the formatters follow the sign-up country in the browser's zone, as before.
// The open business's live reader (S123 - LIVE-L3, live/liveChannel.js): one per person and business, mounted here
// and given to every screen through useLive (live/useLive.js); it is closed before another business's reader opens
// (a business switch) and when the person signs out.
// What the person may see changed (removed, the business deleted, another role): standing.js asks the server and says
// which; `notice` is the one line that tells the person why, until they dismiss it.
// status: 'idle' (nobody signed in) | 'loading' | 'ready' | 'onboarding' | 'error'
// | 'retrying' (service unavailable) | 'two-step-setup' | 'two-step-confirm' (feature 1.11: two-step sign-in comes first)
import { useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { flushSync } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { useAuth } from '../auth/AuthProvider.jsx'
import { createWorkspaceClient, workspaceShape } from './workspaceClient.js'
import { createStanding, keepWhy, takeWhy } from './standing.js'
import { readAiAgain } from './aiState.js'
import { formatsFor } from '../i18n/format.js'
import { createSettingsClient, loadLocale } from './settingsClient.js'
import { personLanguage, saveLanguage } from '../i18n/index.js'
import { installDateDefaults, localeSettings, resetLocale, setPersonLanguage, subscribeLocale } from '../../lib/format.js'
import { clearWorkspace, getWorkspaceState, setWorkspacePerson, subscribeWorkspace } from '../../lib/workspace.js'
import { forgetKeptOutboxes } from '../../lib/keptOutbox.js'
import { createLiveReader } from '../../live/liveChannel.js'
import { LiveProvider } from '../../live/useLive.js'
import { createWorkClient } from '../../hud/work/workClient.js'
import { WorkRecordProvider } from '../../hud/work/workRecord.js'
import { WorkNews } from '../../hud/work/WorkNews.jsx'
import { PictureProvider } from '../../hud/chat2/UserPicture.jsx'
import { WorkspaceContext } from './workspaceContext.js'

export function WorkspaceProvider({ backend, children }) {
  const { user, auth } = useAuth()
  const { t, i18n } = useTranslation()
  const client = useMemo(() => createWorkspaceClient({ backend, auth }), [backend, auth])
  const settings = useMemo(() => createSettingsClient({ backend }), [backend])
  const locale = useSyncExternalStore(subscribeLocale, localeSettings, localeSettings)
  const [localeFor, setLocaleFor] = useState('')    // the business whose settings lib/format.js holds
  const [state, setState] = useState({ status: 'idle' })
  const [switching, setSwitching] = useState(null)     // the name of the business being opened
  const [notice, setNotice] = useState(null)           // why this person sees something else now: { lost } | { name, role }
  const userRef = useRef(user)
  userRef.current = user
  const personId = user ? user.id : null
  const store = useSyncExternalStore(subscribeWorkspace, getWorkspaceState, getWorkspaceState)

  const load = useCallback(() => {
    const person = userRef.current
    if (!person) { setWorkspacePerson(null); setState({ status: 'idle' }); return () => {} }
    let alive = true
    setState((s) => (s.status === 'ready' || s.status === 'retrying' ? s : { status: 'loading' }))
    client.load(person).then((r) => { if (alive) setState(r) }).catch((error) => {
      if (alive) setState({ status: 'error', loadError: { code: error?.code } })
    })
    return () => { alive = false }
  }, [client])
  const retrying = state.status === 'retrying'
  useEffect(() => {
    if (!retrying) return undefined
    let cancel
    const timer = setTimeout(() => { cancel = load() }, 3000)
    return () => { clearTimeout(timer); cancel?.() }
  }, [load, personId, retrying, state])
  // a new token for the same person changes nothing here: only another person does
  useEffect(() => load(), [load, personId])
  const standing = useRef(null)
  useEffect(() => {
    if (!personId) { setNotice(null); return undefined }
    const lost = takeWhy(personId)
    if (lost) setNotice({ lost })
    const mine = standing.current = createStanding({ backend, secondStep: load,
      role: (business, role) => setNotice({ name: business.name, role }),
      lost: (business) => {
        if (client.deleting() === business.id) return false    // the delete window opens the next business itself
        flushSync(() => setSwitching(''))                      // nothing of the lost business stays on the screen
        forgetKeptOutboxes(undefined, business.id)
        keepWhy(personId, business.name)
        clearWorkspace()
        window.location.reload()
        return true
      } })
    const off = backend.on((event) => { if (event === 'refused') mine.ask() })
    return () => { off(); mine.stop() }
  }, [backend, client, load, personId])

  const openBusiness = useCallback(async (target) => {
    setSwitching(target.name || '')
    try { await client.open(target) } catch (e) { setSwitching(null); throw e }
  }, [client])
  const createBusiness = useCallback(async (name) => {
    const made = await client.create(name)
    await openBusiness(made)
  }, [client, openBusiness])

  // the open business follows the store (a rename, a role change), shaped with the person's details
  const workspace = useMemo(() => {
    if (state.status !== 'ready') return null
    const active = store.active
    return active && state.workspace && active.id === state.workspace.id ? { ...state.workspace, ...workspaceShape(active, user), empty: state.workspace.empty } : state.workspace
  }, [state, store.active, user])

  // the open business's settings: loaded once it is open (and again by the Settings window after a save)
  const openId = workspace ? workspace.id : ''
  useEffect(() => {
    if (!openId) { resetLocale(); setLocaleFor(''); return undefined }
    let alive = true
    loadLocale(settings).then(async (view) => {
      if (!alive || !view) return
      installDateDefaults()        // a date written with toLocale*String shows the business's zone too
      setLocaleFor(openId)
      // the app's language is the person's own (feedback item 45): their saved choice when it is enabled,
      // else the business's language, else what is on; a test language and ?lang= are left alone
      if (/-(XA|XB)$/i.test(i18n.language)) return
      let person = ''
      try { person = ((await settings.preferences()) || {}).language || '' } catch { person = '' }
      if (!alive) return
      const next = personLanguage({ person, business: (view.settings || {}).language || '', current: i18n.language, search: window.location.search })
      if (next !== i18n.language) { saveLanguage(next); i18n.changeLanguage(next) }
    })
    return () => { alive = false }
  }, [openId, settings]) // eslint-disable-line react-hooks/exhaustive-deps
  // the live line of this person in this business: the old reader stops (its line closes) before the next one starts
  const [live, setLive] = useState(null)
  const liveAfter = useRef(null)
  liveAfter.current = state.liveAfter
  useEffect(() => {
    if (!personId || !openId) { setLive(null); return undefined }
    const reader = createLiveReader({ backend, person: personId, business: openId, after: liveAfter.current })
    reader.subscribe(['team.members'], () => standing.current?.ask())
    reader.subscribe(['connections.keys', 'team.members'], readAiAgain)   // a key, what a call said of it, or who may change it
    setLive(reader)
    return () => reader.stop()
  }, [backend, personId, openId])
  // dates and amounts are written in the language the person reads the app in (test languages: English rules)
  useEffect(() => {
    setPersonLanguage(/-(XA|XB)$/i.test(i18n.language) ? 'en' : String(i18n.language || 'en').split(/[-_]/)[0])
  }, [i18n.language])

  const formats = useMemo(() => formatsFor({ language: i18n.language, workspace, locale, localeFor }),
    [workspace, i18n.language, locale, localeFor])

  const value = useMemo(() => ({
    status: state.status, loadError: state.loadError || '', offline: !!state.offline,
    workspace, workspaces: store.list, formats, backend, client, settings, switching,
    notice: !notice ? '' : notice.role ? t('ws.access.role', { name: notice.name, role: t(`ws.role.${notice.role}`) })
      : workspace ? t('ws.access.lostNext', { name: notice.lost, next: workspace.name }) : t('ws.access.lost', { name: notice.lost }),
    dismissNotice: () => setNotice(null),
    ready: !user || state.status === 'ready',
    retry: load, openBusiness, createBusiness
  }), [state, notice, t, workspace, store.list, formats, backend, client, settings, switching, user, load, openBusiness, createBusiness])
  // the one read of work on the screen: one record per person and business, shared by the Work
  // window, Background work and the corner count
  const work = useMemo(() => (personId && openId ? createWorkClient({ backend }) : null), [backend, personId, openId])
  return <WorkspaceContext.Provider value={value}><LiveProvider reader={live && live.business === openId && live.person === personId ? live : null}>
    <PictureProvider backend={backend} person={personId} workspace={openId}>
      <WorkRecordProvider client={work}>{work ? <WorkNews /> : null}{children}</WorkRecordProvider>
    </PictureProvider></LiveProvider></WorkspaceContext.Provider>
}

/** For preview pages and tests: the same context with a workspace and a backend of their own. */
export { WorkspaceContext }

export function useWorkspace() {
  const v = useContext(WorkspaceContext)
  if (!v) throw new Error('useWorkspace needs <WorkspaceProvider>')
  return v
}
