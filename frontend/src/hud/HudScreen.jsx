// THE MAIN SCREEN on a computer: the HUD in main mode (/: the centred orb, the greeting, the Overview panel, the corner
// buttons) and in chat mode (/chat: the docked orb and the conversation). The command deck is a place of its own
// (/deck, shell/deck/DeckScreen.jsx), opened from the Overview panel.
// The logic lives beside this file:
//   activity.js        what Kalmex is doing (orb, status bar, waves and thinking indicator read it)
//   chat2/             the one chat screen on the agent runtime (ChatScreen.jsx, useChatRuntime.js)
//   orb/               the gold ring, the particle core, the status bar
//   HudLamp, HudCorner: the lamp and corner controls
// Colors are kit settings (--k-hud-*); every other window and center on this screen is a kit part.
import { refusal } from '../shell/backend/refusal.js'
import { toastRefusal } from '../shell/ui/refusal.jsx'
import './hud.css'
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { usePlaces } from '../shell/places/Places.jsx'
import { partsOf } from '../shell/places/places.js'
import { StageBackground, DoneLight, Title, useKalmex } from '@kalmex/ui/react'
import { useAuth } from '../shell/auth/AuthProvider.jsx'
import { useWorkspace } from '../shell/workspace/WorkspaceProvider.jsx'
import { useAiState, lineKey, watchAiChanges } from '../shell/workspace/aiState.js'
import { unseen, readSeen, markSeen, noticeWords, askToShowResult } from '../shell/workspace/checkLine.js'
import { EmptyWorkspaceWindow, useArrivalNotice } from '../shell/workspace/business-profile/Arrival.jsx'
import { WorkspaceWindows } from '../shell/workspace/WorkspaceWindows.jsx'
import { readOrbScreen } from '../lib/orbScreen.js'
import { config } from '../shell/config.js'
import { c, a } from './tokens.js'
import { useActivity, setActivity, resetActivity, pillState } from './activity.js'
import { FRONT_DESIGN_DEFAULTS } from './orb/frontDesign.js'
import KalmexOrb from './orb/KalmexOrb.jsx'
import { useOrbPhase } from './orb/useOrbPhase.js'
import { useOrbLight } from './orb/useOrbLight.js'
import { orbWord, ringWord } from './orb/orbWords.js'
import OrbStatusBar from './orb/OrbStatusBar.jsx'
import HudLamp, { ICON } from './HudLamp.jsx'
import HudCorner, { HudTopCorner } from './HudCorner.jsx'
import ThinkingIndicator from './ThinkingIndicator.jsx'
// the one chat screen (chat screen slice 1): the approved design, fed only by the agent runtime; no switch
import { ChatScreen } from './chat2/ChatScreen.jsx'
import { useChatRuntime } from './chat2/useChatRuntime.js'
import { columnRows } from './chat2/requestState.js'
import { getWorkspacePerson } from '../lib/workspace.js'
import { useChatFromAddress } from './chat2/useChatFromAddress.js'
import { NameChatDialog } from './chat/NameChatDialog.jsx'
import { createModelsClient } from '../shell/workspace/modelsClient.js'
import { ActionLines } from './ActionLines.jsx'
import { useFlowSwitch } from './flow/FlowPlaces.jsx'
import { Data } from '../lib/kit.js'
import { orbModelWords } from '../shell/workspace/modelChoice.js'
import { useFlag } from '../hooks/useFlag.js'
import { softwareWebGL } from '../lib/glLoss.js'
// the entrance sequence after a log-in: the view builds itself in around the orb, once
import EntranceSequence from './entrance/EntranceSequence.jsx'
import { entranceArmed } from './entrance/entrance.js'
import { releaseOrbBridge } from './entrance/orbBridge.js'
import { useEntranceSystemCheck } from './entrance/useEntranceSystemCheck.js'

// three.js and the bloom load with the orb, after the rest of the screen
const KalmexCore3D = lazy(() => import('./orb/KalmexCore3D.jsx'))

// The full-screen 3D glow is decoration on its own layer. It mounts once the page is idle, so the first
// clicks on the screen's controls are never held up by its loading and first frame, and not at all where
// WebGL is drawn in software (no graphics card: every frame would take the page's only thread; the flat
// ring below it stays).
function useGlowWhenIdle(eager = false) {
  const [on, setOn] = useState(false)
  useEffect(() => {
    // the entrance after a log-in mounts it at once, so its first frames fall in the entrance's hold
    if (eager) { if (!softwareWebGL()) setOn(true); return undefined }
    const idle = window.requestIdleCallback || ((fn) => setTimeout(fn, 300))
    const cancel = window.cancelIdleCallback || clearTimeout
    // the WebGL probe itself costs a context: it runs in the idle time too, once per page (softwareWebGL caches)
    const id = idle(() => { if (!softwareWebGL()) setOn(true) }, { timeout: 1500 })
    return () => cancel(id)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  return on
}

// the device asks for less motion (or the check runs with it): the full-screen glow then draws only on change
const REDUCE = '(prefers-reduced-motion: reduce)'
const reduceNow = () => typeof window !== 'undefined' && !!window.matchMedia && window.matchMedia(REDUCE).matches
const onReduce = (fn) => {
  if (typeof window === 'undefined' || !window.matchMedia) return () => {}
  const m = window.matchMedia(REDUCE)
  m.addEventListener('change', fn)
  return () => m.removeEventListener('change', fn)
}

// The orb ring docks to the upper corner in chat mode (the original's CHAT_T); in a right-to-left
// language it docks to the mirrored corner. The dock is hud.css's (--hud-orb-dock-*), which the chat's panel also
// reads to keep under the ring on a narrow screen.
const CHAT_T = 'translate(var(--hud-orb-dock-x), var(--hud-orb-dock-y)) scale(var(--hud-orb-dock-scale))'
const CHAT_T_RTL = 'translate(calc(-1 * var(--hud-orb-dock-x)), var(--hud-orb-dock-y)) scale(var(--hud-orb-dock-scale))'

// the waves follow the orb's own design values (the shipped look)
const WAVE_KEYS = ['waveThickness', 'waveGlow', 'shaderStrength', 'waveDefinition', 'waveAmplitude', 'waveSpread',
  'waveSparkleDensity', 'waveSparkleBrightness', 'waveDustAmount', 'waveDustSize', 'waveDustDistance', 'waveDustSpeed',
  'waveIdleSpeed', 'waveListeningSpeed', 'waveSpeakingSpeed']
const WAVE_DESIGN = Object.fromEntries(WAVE_KEYS.map((k) => [k, FRONT_DESIGN_DEFAULTS[k]]))

function readPref(key, fallback) { try { const v = localStorage.getItem(key); return v == null ? fallback : v === '1' } catch { return fallback } }
function writePref(key, on) { try { localStorage.setItem(key, on ? '1' : '0') } catch { /* private mode */ } }

export default function HudScreen({ chat = false }) {
  const { t, i18n } = useTranslation()
  const { auth, user } = useAuth()
  const { workspace, formats, backend, settings: settingsClient } = useWorkspace()
  const { toast } = useKalmex()
  useArrivalNotice()
  const rtl = i18n.dir(i18n.language) === 'rtl'

  // once per log-in the view starts as its background only and builds in (reduced motion: a short fade)
  // ('hold': the background only while the view mounts, then 'run'; see hud/entrance/EntranceSequence.jsx)
  const [entrance, setEntrance] = useState(() => (entranceArmed() ? (reduceNow() ? 'fade' : 'hold') : null))
  const startEntrance = useCallback(() => { releaseOrbBridge(); setEntrance((v) => (v === 'hold' ? 'run' : v)) }, [])
  const builtEntrance = useCallback(() => setEntrance(null), [])
  const endEntrance = useCallback(() => { releaseOrbBridge(); setEntrance(null) }, [])
  const entranceAttr = entrance || undefined

  const activity = useActivity()
  const orbPhase = useOrbPhase(activity)
  const orbState = activity.state
  const chatOpen = !!chat

  // Retire the former display preference on browsers returning from an earlier build.
  useEffect(() => {
    try { localStorage.removeItem('kalmex.hud.theme') } catch { /* storage unavailable */ }
  }, [])
  const [wavesOn, setWavesOn] = useState(() => readPref('kalmex.hud.waves', true))
  const [flowOn, setFlowOn] = useFlowSwitch()            // the steps of an answer under the orb (hud/flow)
  const toggleWaves = () => setWavesOn(v => { writePref('kalmex.hud.waves', !v); return !v })
  // the model setting (the composer's quick select, the quiet line and the modes menu's AI models)
  const models = useMemo(() => createModelsClient({ backend }), [backend])

  // The conversation (chat mode): the one chat screen's runtime, mounted with the screen so the chat menu, the
  // lamp's light, the entrance check and the orb follow the same chat that is on screen (hud/chat2/useChatRuntime.js)
  const rt = useChatRuntime({ backend, me: getWorkspacePerson() })
  useChatFromAddress(rt)
  const [exportMsg, setExportMsg] = useState('')
  const [connectionView, setConnectionView] = useState(null)
  const navigate = useNavigate()                      // main and chat are two addresses of this screen (/, /chat); the deck is /deck
  // the window that is open over this screen, by its name ('businesses', 'settings:region', 'work' ...), and the way to it
  const { place, open, close, leaveTo } = usePlaces()
  const people = place?.name || null
  const toggle = (name) => (people === name ? close() : open(name))
  const [checkStatus, setCheckStatus] = useState(null)
  useEffect(() => {
    if (!checkStatus) return
    const timer = setTimeout(() => setCheckStatus(null), 5000)
    return () => clearTimeout(timer)
  }, [checkStatus])
  const entranceCheck = useEntranceSystemCheck({
    onStatus: chatOpen ? undefined : setCheckStatus,
    ready: !entrance, backend, personId: user?.id, workspaceId: workspace?.id, people, open,
  })
  // the quiet line names the model a new chat's replies run on (GET /models, the one setting's reader; S10 - M4)
  // (read here: the shared hook reads only for an open chat, and a new chat has none yet)
  const [modelView, setModelView] = useState(null)
  const [modelStamp, setModelStamp] = useState(0)      // bumped at once by every change of model, key or state (kalmex-ai-changed)
  useEffect(() => {
    const again = () => setModelStamp((n) => n + 1)
    return watchAiChanges(again)
  }, [])
  useEffect(() => {
    let active = true
    models.view(null).then(view => { if (active) setModelView(view) }).catch(() => {})
    return () => { active = false }
  }, [models, people, chatOpen, modelStamp])
  const aiState = useAiState(backend, workspace?.id)
  const modeWords = useMemo(() => {
    if (!modelView) return null
    const text = orbModelWords(t, modelView, aiState)
    return { text, label: t('models.hud.aria', { model: text }) }
  }, [modelView, aiState, t])
  // the device asks for less motion: the orb stays still
  const reduceMotion = useSyncExternalStore(onReduce, reduceNow, () => false)
  useOrbLight(orbPhase.phase)
  const glow = useGlowWhenIdle(entrance === 'hold')
  const aiKey = lineKey(aiState)
  // the check of the person's model (S10.33 E8): its result is a notice with a button that opens it, until it was opened
  const [seenCheck, setSeenCheck] = useState(readSeen)
  const check = aiState && aiState.check ? aiState.check : null
  const checkNews = !!check && (check.phase === 'running' || unseen(check, seenCheck))
  const openCheck = useCallback(() => { askToShowResult(); markSeen(check); setSeenCheck(String(check && check.id)); open('models') }, [check, open])   // eslint-disable-line react-hooks/exhaustive-deps
  const wasChecking = useRef(false)
  useEffect(() => {
    const now = !!check && check.phase === 'running'
    if (wasChecking.current && check && !now && check.phase !== 'stopped' && people !== 'models') {
      const words = noticeWords(check)
      toast(t(words.key, words.params))
    }
    wasChecking.current = now
  }, [check && check.phase])   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (people === 'models' && check && check.phase !== 'running') { markSeen(check); setSeenCheck(String(check.id)) } }, [people, check && check.id, check && check.phase])   // eslint-disable-line react-hooks/exhaustive-deps
  const checkWords = check && check.phase !== 'running' && unseen(check, seenCheck) ? noticeWords(check) : null
  const aiNotice = checkWords ? { state: 'check', text: t(checkWords.key, checkWords.params), action: t('hud.ai.check.open'), onAction: openCheck }
    : aiKey ? { state: aiState.state, text: t(aiKey), action: aiState.can_add_key ? t(aiState.state === 'no_key' ? 'hud.ai.line.button' : 'hud.ai.line.look') : null, onAction: () => open('models') } : null
  const closeChat = useCallback(() => navigate('/'), [navigate])
  const connectionsFlag = useFlag('connections')
  // Copy chat: the person's lines and Kalmex's words (its first line when work started, and each answer) in order
  // The words come from the chat as it is now: after a fact was forgotten the chat reads itself again from zero, and a
  // copy made before that is over could still hold the fact, so it waits (a few seconds) until the chat is current.
  const latest = useRef(rt)
  latest.current = rt
  const exportChat = async () => {
    for (let waited = 0; !latest.current.isCurrent() && waited < 50; waited += 1) await new Promise(done => setTimeout(done, 100))
    if (!latest.current.isCurrent()) { setExportMsg(refusal(t, 'hud.chatMenu.copyNotCurrent')); setTimeout(() => setExportMsg(''), 2500); return }
    const lines = []
    for (const row of columnRows(latest.current.state).filter(r => !r.late)) {
      const req = row.request
      if ((req.message || '').trim()) lines.push(`${t('hud.chat.exportYou')}: ${req.message.trim()}`)
      for (const said of [req.ack, req.answer && req.answer.text]) if ((said || '').trim()) lines.push(`${t('app.name')}: ${said.trim()}`)
    }
    const text = lines.join('\n\n')
    try { await navigator.clipboard.writeText(text || t('hud.chat.exportEmpty')); setExportMsg(t('hud.chatMenu.copied')) }
    catch { setExportMsg(refusal(t, 'hud.chatMenu.copyFailed')) }
    setTimeout(() => setExportMsg(''), 2500)
  }
  const [starting, setStarting] = useState(false)
  const startChat = async () => {
    if (starting) return false
    setStarting(true)
    const created = await rt.actions.newChat()
    setStarting(false)
    if (!created) toastRefusal(toast, refusal(t, 'hud.chatMenu.failed'))
    return created
  }
  const newChat = async () => { if (await startChat() && (!chatOpen || people)) leaveTo('/chat') }
  const openChat = (cid, rid) => { rt.actions.openChat(cid, rid); leaveTo('/chat') }
  // Name this chat: a small dialog (S14 round 8; it used to answer "not connected")
  const [naming, setNaming] = useState(false)
  const [named, setNamed] = useState(false)          // the chat's name really saved: the done light shows for a few seconds
  useEffect(() => { if (!named) return undefined; const id = setTimeout(() => setNamed(false), 6000); return () => clearTimeout(id) }, [named])
  const nameChat = () => setNaming(true)

  // Restore the idle state when leaving the HUD.
  useEffect(() => () => resetActivity(), [])

  // test and dev builds can drive the orb states from the console or a test (never in production)
  useEffect(() => {
    if (!config.testLanguages) return undefined
    window.__kalmexHud = { setActivity, resetActivity }
    return () => { delete window.__kalmexHud }
  }, [])

  // the Overview list: the open business first (its real name; it opens the Businesses window), then the command deck and the tasks
  const tiles = useMemo(() => [
    { key: 'business', label: workspace ? <Data of="business">{workspace.name}</Data> : '', aria: t('ws.biz.button', { name: workspace ? workspace.name : '' }),
      icon: ICON.business, popup: true, pressed: people === 'businesses', testid: 'business-switcher' },
    { key: 'deck', label: t('hud.tile.deck'), icon: ICON.deck },
    { key: 'tasks', label: t('ws.tasks.title'), icon: ICON.tasks }
  ], [t, workspace, people])
  // the business windows are one centred panel; the work, the chats and a check over the chat keep the column at the end
  const area = partsOf(people)[0]
  const centred = people && !['work', 'chats'].includes(area) && !(chatOpen && ['system-check', 'system-check-auto'].includes(area))
  const firstName = (workspace?.ownerName || '').split(/\s+/)[0]

  return (
    <main aria-label={t("app.name")}>
    <Title as="h1" visuallyHidden>{t('app.name')}</Title>
    <div className="hud-root" data-hud="root" data-mode={chatOpen ? 'chat' : 'main'} data-orb-state={orbState}
      data-entrance={entranceAttr}>
      {/* The ground centres on the orb and lifts in chat. */}
      <div aria-hidden="true" data-hud="ground" style={{
        position: 'fixed', inset: 0, zIndex: -2, pointerEvents: 'none',
        background: !chatOpen
            ? `radial-gradient(ellipse at center, ${c('ground-center')}, ${c('ground-edge')})`
            : `radial-gradient(ellipse 95% 88% at 50% 42%, ${c('ground-center')} 0%, ${c('ground-mid')} 38%, ${c('ground-deep')} 72%, ${c('ground-edge')} 100%)`,
      }} />
      {wavesOn && <StageBackground visualState={orbState} orb={readOrbScreen} design={WAVE_DESIGN} />}
      {/* LIGHT-CAST - the core throws cyan light onto the ground, tracking the docked orb in chat */}
      {chatOpen && (
        <div aria-hidden="true" style={{
          position: 'fixed', inset: 0, zIndex: 1, pointerEvents: 'none', mixBlendMode: 'screen',
          background: `radial-gradient(circle at ${rtl ? '17% 25%' : '83% 25%'}, ${a('cast', 0.18)} 0%, ${a('cast-mid', 0.08)} 30%, ${a('cast-edge', 0)} 62%)`,
          transition: 'background 0.6s ease',
        }} />
      )}

      {/* RING FRAME - only the ring is transformed (docked in chat); the particle canvas stays full-screen
          and the ball tracks the ring's on-screen position, so they never drift apart */}
      <div data-entrance-part="orb" style={{
        position: 'fixed', inset: 0, zIndex: 15, pointerEvents: 'none',
        transformOrigin: '50% 50%',
        transform: chatOpen ? (rtl ? CHAT_T_RTL : CHAT_T) : 'none',
        transition: 'transform 0.6s cubic-bezier(0.4,0,0.2,1)',
      }}>
        <div data-kalmex-orb style={{
          position: 'absolute', inset: 0,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          zIndex: 15, pointerEvents: 'none',
        }}>
          <KalmexOrb state={orbPhase.phase} ticks={orbPhase.ticks} lit={orbPhase.lit} word={chatOpen ? ringWord(t, orbPhase) : undefined}
            wordIsData={!!orbPhase.step} />
        </div>
      </div>

      {/* KALMEX CORE - cyan particles, always full-screen; the ball moves to the ring in 3D */}
      {glow ? (
        <Suspense fallback={null}>
          <div aria-hidden="true" data-entrance-part="core" style={{ position: 'fixed', inset: 0, zIndex: 15, pointerEvents: 'none' }}>
            <KalmexCore3D state={orbPhase.phase} docked={chatOpen} still={reduceMotion}
              boil={entrance === 'run'} />
          </div>
        </Suspense>
      ) : null}

      {/* Status bar - main mode only */}
      {!chatOpen && <OrbStatusBar state={orbPhase.phase} label={orbWord(t, orbPhase)} mode={checkStatus ? { text: checkStatus, label: checkStatus } : modeWords} />}

      <div className="hud-header">
        <HudLamp chatOpen={chatOpen} name={firstName} formats={formats} notice={aiNotice}
          connected={rt.status === 'live'}
          tiles={tiles} onTile={(key) => {
            if (key === 'business') toggle('businesses')
            else open(`/${key}`)
          }} lines={<ActionLines logOpen={people?.startsWith('actions')} onOpen={outcome => open(outcome === 'attention' ? 'work:waiting' : `actions:${outcome}`)} />} />

        {/* a notice stands here in the chat: between the chat (or the lamp) and the corner, over no words and no button */}
        {chatOpen ? <div className="hud-notice-place" data-k-notice-place="" /> : null}

        <HudTopCorner
          onLogout={() => auth.signOut()}
          saveLanguage={(code) => settingsClient.savePreferences({ language: code })} />
      </div>

      <HudCorner
        main={!chatOpen} starting={starting} onCloseChat={closeChat}
        chat={{ onNew: newChat, onSave: nameChat, onExport: exportChat, exportMsg, onChats: () => toggle('chats') }}
        work={{ open: people === 'work:waiting', onOpen: () => toggle('work:waiting') }}
        modes={{ wavesOn, onToggleWaves: toggleWaves, flowOn, onToggleFlow: chatOpen ? () => setFlowOn(!flowOn) : null,
          onModel: () => open('models') }} />

      {/* Chat dim (chat mode only) - a light vignette so the chat reads; the orb stays crisp in the corner */}
      <div aria-hidden="true" style={{
        position: 'fixed', inset: 0, zIndex: 12,
        background: `radial-gradient(ellipse 60% 70% at ${rtl ? '62%' : '38%'} 60%, ${a('vignette', 0.55)}, transparent 75%)`,
        opacity: chatOpen ? 1 : 0, pointerEvents: 'none', transition: 'opacity 0.4s ease',
      }} />

      {pillState(activity, chatOpen) && <ThinkingIndicator />}

      {/* Chat mode */}
      {chatOpen && <ChatScreen connectionView={connectionView} settingsWindow={people} formats={formats} runtime={rt}
        onConnections={connectionsFlag.on ? () => open('connections') : null} backend={backend} workspaceRole={workspace?.role} onClose={closeChat}
        onHistory={() => open('/history')} onModels={() => open('models')} onWork={() => open('work:waiting')} orbRight
        flowOn={flowOn && !entrance} onFlowClose={() => setFlowOn(false)} />}

      {/* the entrance sequence: the ignition, the frame and the system check over the arriving view */}
      {entrance ? <EntranceSequence mode={entrance} onStart={startEntrance} onBuilt={builtEntrance} onDone={endEntrance} /> : null}
    </div>
    {/* Every other window on this screen is a kit part, in one column so none covers another: the work center (when
        opened) and the empty workspace.
        The column sits outside the copied HUD (.hud-root), so the HUD's own base font and resets never
        reach the kit's parts: they render exactly as on any kit page. */}
    {/* the open business's name sits in the Overview panel (the lamp) and opens the Businesses window; that window
        and the ones it opens (settings, connections, models, background work, usage) are one centered panel,
        wide enough for their forms; the work center keeps the upper end column */}
    <div className="hud-windows k-over" data-hud="windows" data-layout={centred ? 'center' : undefined} data-entrance={entranceAttr}>
      <WorkspaceWindows onConnectionsView={setConnectionView} entranceCheck={entranceCheck} connectionsOn={connectionsFlag.on}
        onSignOut={() => auth.signOut()} onOpenChat={openChat} check={checkNews ? check : null} onOpenCheck={openCheck}
        chats={chatOpen ? { chats: rt.chats, current: rt.cid, onOpen: openChat, onNew: newChat, onTrashedCurrent: startChat } : null} />
      {naming && <NameChatDialog chats={rt.chats} cid={rt.cid} startedAt={rt.head && (rt.head.started_at || rt.head.created_at)}
        onClose={() => setNaming(false)} onDone={() => setNamed(true)} />}
      {named && <DoneLight>{t('hud.chatName.saved')}</DoneLight>}
      {!chatOpen && !people && workspace?.empty && <EmptyWorkspaceWindow onStart={() => leaveTo('/chat')} />}
    </div>
    </main>
  )
}
