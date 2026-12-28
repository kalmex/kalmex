// S28 - CHAT-EXCHANGE-WINDOW fix 2: the real chat screen (hud/chat2/ChatScreen.jsx with its own runtime and stream
// reader) in the HUD's chat mode or on the phone page, drawn from one case of src/hud/chat2/exchangeCaseFakes.mjs. The
// browser test (src/hud/chat2/exchangeBrowser.mjs) calls `window.__show({ frames, setup, phone })`; only
// the backend's answers are fixed here. No backend, provider or network call. Not part of the build.
import React, { useSyncExternalStore } from 'react'
import { createRoot } from 'react-dom/client'
import { KalmexProvider } from '@kalmex/ui/react'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import '../src/hud/hud.css'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import ChatScreen from '../src/hud/chat2/ChatScreen.jsx'
import { ChatKeep } from '../src/hud/chat2/chatKeep.js'
import { PHONE } from '../src/shell/phone.js'
import { c } from '../src/hud/tokens.js'
import { MemoryRouter } from 'react-router-dom'
import { Places, usePlaces } from '../src/shell/places/Places.jsx'

const i18n = initI18n({ language: new URLSearchParams(location.search).get('lang') || 'en' })
document.documentElement.lang = i18n.language
document.documentElement.dir = i18n.dir()
const ME = 'p1'

import { backendOf } from './chat-backend.mjs'

function Ground() {
  return <div aria-hidden="true" data-hud="ground" style={{ position: 'fixed', inset: 0, zIndex: -2, pointerEvents: 'none',
    background: `radial-gradient(ellipse 95% 88% at 50% 42%, ${c('ground-center')} 0%, ${c('ground-mid')} 38%, ${c('ground-deep')} 72%, ${c('ground-edge')} 100%)` }} />
}

function Screen({ shown }) {
  const backend = backendOf(shown, () => {
    if (shown.version === n) window.__exchangeStreamReady = true
  })
  const screen = <ChatScreen workspaceRole="owner" onConnections={() => {}} mayOffer={shown.mayOffer ?? true} backend={backend} me={ME} phone={!!shown.phone} orbRight={!shown.phone}
    onClose={shown.phone ? undefined : () => {}} onHistory={() => {}} onModels={() => {}} onWork={shown.setup?.openItems ? () => {} : undefined} />
  return shown.phone ? (
    <main className="hud-root hud-phone" data-hud="root" data-mode="chat" data-phone="true" aria-label={i18n.t('hud.tile.chat')}>
      <h1 className="k-sr-only">{i18n.t('hud.tile.chat')}</h1>
      {screen}
    </main>
  ) : (
    <main aria-label={i18n.t('app.name')}>
      <h1 className="k-sr-only">{i18n.t('app.name')}</h1>
      <div className="hud-root" data-hud="root" data-mode="chat">
        <Ground />
        {screen}
      </div>
    </main>
  )
}

/** As the app draws its workspace (shell/App.jsx): the phone page or the HUD by the app's one switch (PHONE), asked
 *  live, each its own screen with its own runtime (a crossing draws the other afresh), under the chat's one store of
 *  what the person is doing (chatKeep.js, as App.jsx's ChatKeepScope). S28 - CHAT-PANEL-NARROW fix 2.*/
const onSwitch = (fn) => { const m = matchMedia(PHONE); m.addEventListener('change', fn); return () => m.removeEventListener('change', fn) }
function Follow({ shown }) {
  const phone = useSyncExternalStore(onSwitch, () => matchMedia(PHONE).matches)
  return <ChatKeep scope="p1:w1"><Screen key={phone ? 'phone' : 'hud'} shown={{ ...shown, phone }} /></ChatKeep>
}

/** For a case whose buttons open windows and pages (`setup.places`): the app's own places, told to the test. */
function Told({ children }) {
  window.__places = usePlaces().path.map(p => p.name)
  return children
}
const placed = (on, screen) => on ? <MemoryRouter><Places scope="p1:w1"><Told>{screen}</Told></Places></MemoryRouter> : screen

let root = null
let n = 0
/** Draw one case afresh: the old screen goes (its stream and outbox with it), this browser's kept outbox is the case's. */
window.__show = (shown) => {
  if (root) root.unmount()
  for (const key of Object.keys(localStorage)) if (key.startsWith('kalmex.chat')) localStorage.removeItem(key)
  for (const [key, value] of Object.entries(shown.setup?.outbox || {})) localStorage.setItem(key, value)
  for (const el of [...document.body.children]) if (el.id !== 'root' && el.tagName !== 'SCRIPT') el.remove()
  root = createRoot(document.getElementById('root'))
  n += 1
  window.__exchangeStreamReady = false
  const current = { ...shown, version: n }
  root.render(
    <KalmexProvider key={n} person={ME} messages={kitMessages(i18n.t.bind(i18n))}>
      {shown.follow ? <Follow shown={current} />
        : <ChatKeep scope="p1:w1" initial={shown.setup?.kept}>{placed(shown.setup?.places, <Screen shown={current} />)}</ChatKeep>}
    </KalmexProvider>,
  )
  return n
}
document.body.dataset.fixture = 'ready'
