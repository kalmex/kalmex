// The system check's window on made-up answers, for its browser test. Not part of the build.
import { useMemo, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { useTranslation } from 'react-i18next'
import '@fontsource/sora/400.css'
import '@fontsource/heebo/hebrew-400.css'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import { KalmexProvider, WindowLayer, Text } from '@kalmex/ui/react'
import { initI18n, kitMessages } from '../shell/i18n/index.js'
import SystemCheckWindow from '../hud/entrance/SystemCheckWindow.jsx'
import { CHECKS } from '../hud/entrance/systemCheck.js'

initI18n()
const params = new URLSearchParams(location.search)
const backend = { async json() {
  const state = params.get('state')
  if (state === 'timeout') return new Promise(() => {})
  return CHECKS.filter(key => key !== 'service')
    .map(key => ({ key, state: ({ pass: 'ok', fail: 'failed' })[state] || 'not_tested', action: 'connections',
      ...(state === 'fail' && key === 'connections' ? { reasons: ['revoked_or_expired'] } : {}), ...(state === 'fail' && key === 'backup' ? { code: 'backup_invalid' } : {}) }))
} }
function Content() {
  const [open, setOpen] = useState(true)
  const [target, setTarget] = useState('')
  return <main>{open ? <WindowLayer><SystemCheckWindow backend={backend} workspaceId="fake-business"
    onClose={() => setOpen(false)} onBack={() => { setTarget('businesses'); setOpen(false) }}
    onFix={setTarget} /></WindowLayer> : null}<Text role="status">{target}</Text></main>
}
function Preview() {
  const { t, i18n } = useTranslation()
  const messages = useMemo(() => kitMessages(t), [t, i18n.language])
  return <KalmexProvider lang={i18n.language} messages={messages}><Content /></KalmexProvider>
}
createRoot(document.getElementById('root')).render(<Preview />)
