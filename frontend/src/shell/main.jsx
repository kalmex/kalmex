// Entry of the Kalmex web app. Loads the kit's settings and parts once, the kit's fonts (served with the
// app, no outside font service), starts the words, then renders the app shell.
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource/michroma/400.css'
import '@fontsource/sora/200.css'
import '@fontsource/sora/300.css'
import '@fontsource/sora/400.css'
import '@fontsource/sora/500.css'
import '@fontsource/sora/600.css'
// Sora has no Hebrew letters and lacks some currency signs: Heebo's Hebrew file (which has them) comes next in the kit's
// font stack, so neither falls to a system font that may draw an empty box
import '@fontsource/heebo/hebrew-300.css'
import '@fontsource/heebo/hebrew-400.css'
import '@fontsource/heebo/hebrew-500.css'
import '@fontsource/heebo/hebrew-600.css'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import { initI18n } from './i18n/index.js'
import { captureEmailLinks } from './auth/emailLinks.js'
import App from './App.jsx'

async function start() {
  let Screen = App, language
  // a development or test build also speaks the test languages, when the address (?lang=) or the page before asks for one
  if ((import.meta.env.DEV || import.meta.env.VITE_TEST_LANGS === '1') && (/[?&]lang=(?!en(&|$))/.test(location.search) || localStorage.getItem('kalmex.test.lang'))) {
    language = (await import('./i18n/pseudo.js')).offerTestLanguages()
  }
  // development has the kit's reference page
  if (import.meta.env.DEV) {
    const reference = (await import('./dev/referenceGate.js')).referencePage(import.meta.env, location.pathname)
    if (reference) Screen = (await reference).default
  }
  initI18n({ language })
  // Send a confirmation or password reset link to its screen before the router redirects.
  captureEmailLinks()
  createRoot(document.getElementById('root')).render(<StrictMode><Screen /></StrictMode>)
}
start()
