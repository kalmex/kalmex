// Entry of the Kalmex web app. Loads the kit's settings and parts once, the kit's fonts (served with the
// app, no outside font service), starts the translations, then renders the app shell.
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
import { config } from './config.js'
import { initI18n } from './i18n/index.js'
import { captureEmailLinks } from './auth/emailLinks.js'
import App from './App.jsx'

initI18n({ withTest: config.testLanguages })
// Send a confirmation or password reset link to its screen before the router redirects.
captureEmailLinks()

const mount = Screen => createRoot(document.getElementById('root')).render(<StrictMode><Screen /></StrictMode>)
const devRoutes = import.meta.env.DEV && import.meta.glob('./dev/referenceGate.js', { eager: true, import: 'referencePage' })
const reference = devRoutes && devRoutes['./dev/referenceGate.js']?.(import.meta.env, location.pathname)
if (reference) reference.then(({ default: Screen }) => mount(Screen))
else mount(App)
