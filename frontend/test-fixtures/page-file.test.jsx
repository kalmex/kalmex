// The app's own parts around a screen that is loaded later, for src/lib/pageFile.browser.test.mjs: the words being written, the line about
// a newer version and the error screen. `window.__keep(name, value)` puts something into the store of what the person is doing.
import { Suspense, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { KalmexProvider } from '@kalmex/ui/react'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import WebUpdate from '../src/hud/WebUpdate.jsx'
import { ChatKeep, useChatStore, useKept } from '../src/hud/chat2/chatKeep.js'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import { ErrorBoundary } from '../src/shell/screens/misc.jsx'
import { later } from '../src/lib/pageFile.js'
import { webBuild } from '../src/lib/appVersion.js'

const i18n = initI18n({ language: 'en' })
const Screen = later(() => import('./page-file-screen.jsx'))

function Writing({ onLeave }) {
  const [draft, setDraft] = useKept('draft', '')
  return <main><textarea aria-label="Message" value={draft} onChange={e => setDraft(e.target.value)} /><button onClick={onLeave}>Open</button></main>
}
function Page() {
  window.__keep = useChatStore().set
  const [away, setAway] = useState(false)
  return away ? <Suspense fallback={<p>Loading</p>}><Screen /></Suspense> : <Writing onLeave={() => setAway(true)} />
}
document.body.dataset.build = webBuild
createRoot(document.getElementById('root')).render(<KalmexProvider person="p1" messages={kitMessages(i18n.t.bind(i18n))}>
  <ChatKeep scope="p1:w1"><WebUpdate scope="p1:w1" /><ErrorBoundary><Page /></ErrorBoundary></ChatKeep></KalmexProvider>)
