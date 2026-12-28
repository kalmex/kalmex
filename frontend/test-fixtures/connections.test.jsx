// The real Connections window over a backend that answers from memory, for src/shell/workspace/connections.browser.test.mjs.
//   window.__show(view, answers)  draws the window afresh with this answer of GET /connections; answers: what a changing
//                                 request returns, by "METHOD path" ({ error: code } refuses)
//   window.calls                  every change the window asked the backend for: [method, path, body]
import { flushSync } from 'react-dom'
import { createRoot } from 'react-dom/client'
import '@fontsource/michroma/400.css'
import '@fontsource/sora/300.css'
import '@fontsource/sora/400.css'
import '@fontsource/sora/500.css'
import '@fontsource/sora/600.css'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import { KalmexProvider, WindowLayer } from '@kalmex/ui/react'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import { WorkspaceContext } from '../src/shell/workspace/WorkspaceProvider.jsx'
import { ConnectionsWindow } from '../src/shell/workspace/ConnectionsWindow.jsx'

const i18n = initI18n({ language: 'en' })
const root = createRoot(document.getElementById('root'))
let version = 0
window.__show = (view, answers = {}) => {
  window.calls = []
  const backend = { async json(path, { method = 'GET', body } = {}) {
    if (method === 'GET') {
      const refused = answers[`GET ${path}`]          // { error, times }: so many reads fail, the next one is answered
      if (refused?.times > 0) { refused.times -= 1; throw Object.assign(new Error('refused'), { status: 503, code: refused.error || undefined }) }
      return view
    }
    window.calls.push([method, path, body ? JSON.parse(body) : null])
    const answer = answers[`${method} ${path}`] || {}
    if (answer.error) throw Object.assign(new Error(answer.error), { code: answer.error })
    if (answer.view) view = answer.view
    return answer
  } }
  flushSync(() => root.render(                 // the window before is gone when this returns: who waits for a row finds a new one
    <KalmexProvider key={++version} person="p1" messages={kitMessages(i18n.t.bind(i18n))}>
      <WorkspaceContext.Provider value={{ workspace: { id: 'w1', name: 'Corner Bakery' }, backend }}>
        <WindowLayer><ConnectionsWindow onClose={() => {}} /></WindowLayer>
      </WorkspaceContext.Provider>
    </KalmexProvider>,
  ))
}
document.body.dataset.fixture = 'ready'
