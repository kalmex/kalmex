import { useCallback, useEffect, useState, useSyncExternalStore } from 'react'
import { Button, Cluster, List, QuietButton, Text, WindowFoot } from '@kalmex/ui/react'
import { useTranslation } from 'react-i18next'
import { latestWeb, webBuild } from '../lib/appVersion.js'
import NEWS from '../../news.json'
import { transferDrafts, useChatStore } from './chat2/chatKeep.js'
import { getActivity } from './activity.js'
import { holdsPage } from '../lib/pageFile.js'

function occupied() {
  if (getActivity().state !== 'idle' || navigator.mediaSession?.playbackState === 'playing') return true
  const windows = '[role="dialog"], [role="alertdialog"], [role="menu"], .k-pop, .k-win [data-k-close], [data-hud="windows"] > *'
  const running = '[aria-busy="true"], [data-state="streaming"], [data-state="sending"], [data-recording="true"]'
  if (document.querySelector(windows) || document.querySelector(running)) return true
  return [...document.querySelectorAll('audio, video')].some(el => !el.paused) || typing()
}
/** A field on the screen holds words or files. */
function typing() {
  return [...document.querySelectorAll('input, textarea, [contenteditable="true"]')].some(el => {
    if (el.type === 'file') return !!el.files?.length
    if (el.matches('[type="checkbox"], [type="radio"], [type="range"], [type="button"], [type="submit"]')) return false
    return el.getClientRects().length && (el.value || el.isContentEditable && el.textContent)
  })
}

const tried = (id) => { try { return sessionStorage.getItem('kalmex.update.tried.' + id) } catch { return null } }

/** The line at the top: a newer Kalmex is out (Reload), or this window just took it by itself (Done). Both say what is new. */
export default function WebUpdate({ scope, build = webBuild }) {
  const { t } = useTranslation()
  const store = useChatStore()
  const [available, setAvailable] = useState(null)      // { id, news }
  const [taken, setTaken] = useState(() => !!build && tried(build) === 'itself')
  const [open, setOpen] = useState(false)
  const hasFiles = useSyncExternalStore(store.subscribe,
    () => !!available && store.writing().attached)
  // why: 'pressed', 'idle' (the person comes back and does nothing here), 'gone' (a file of this version is needed and not there any more)
  const reload = useCallback((id, why) => {
    const { drafts, attached, forms } = store.writing()
    if (attached) return false
    if (why !== 'pressed' && forms) return false
    if (why === 'idle' && (drafts.length || occupied())) return false
    if (why === 'gone' && typing()) return false
    try {
      const key = 'kalmex.update.tried.' + id
      if (sessionStorage.getItem(key)) return false
      if (drafts.length) transferDrafts(scope, drafts)
      sessionStorage.setItem(key, why === 'pressed' ? '1' : 'itself')
    } catch { return false } // Without tab storage we cannot guarantee a safe transfer or a single attempt.
    location.reload()
    return true
  }, [scope, store])

  useEffect(() => holdsPage({
    renew(latest) {
      if (reload(latest.id, 'gone')) return true
      if (!tried(latest.id)) setAvailable(latest)
      return false
    },
    carry() {
      const { drafts } = store.writing()
      try { if (drafts.length) transferDrafts(scope, drafts) } catch { /* no tab storage */ }
    },
  }), [reload, scope, store])

  useEffect(() => {
    if (!build) return
    let pending
    async function check(returned) {
      pending?.abort()
      if (document.visibilityState !== 'visible') return
      const controller = pending = new AbortController()
      const timer = setTimeout(() => controller.abort(), 8000)
      const latest = await latestWeb(controller.signal), id = latest?.id
      clearTimeout(timer)
      if (controller.signal.aborted || document.hidden) return
      try {
        if (!id || id === build || sessionStorage.getItem('kalmex.update.tried.' + id)) {
          setAvailable(null)
          return
        }
      } catch { return }
      setAvailable(latest)
      if (returned) reload(id, 'idle')
    }
    const back = () => check(true)
    const timer = setInterval(() => check(false), 600000)
    document.addEventListener('visibilitychange', back)
    return () => {
      pending?.abort()
      clearInterval(timer)
      document.removeEventListener('visibilitychange', back)
    }
  }, [build, reload])
  if (!available && !taken) return null
  const news = available ? available.news : NEWS[0].new
  const done = () => { setTaken(false); try { sessionStorage.setItem('kalmex.update.tried.' + build, '1') } catch { /* private mode */ } }
  return <div role="status" className="web-update" data-testid="web-update" style={{
    position: 'fixed', insetBlockStart: 'max(8px, env(safe-area-inset-top))', insetInlineStart: 'var(--web-update-start, 8px)',
    insetInlineEnd: 'var(--web-update-end, 8px)', marginInline: 'auto', width: 'fit-content', maxWidth: 'calc(100% - 16px)', zIndex: 250,
  }}>
    <Cluster glass>
      <div style={{ display: 'grid', gap: 'var(--k-gap-inline)', minWidth: 'min(330px, 100%)' }}>
        <Text>{t(available ? 'app.versionReady' : 'app.versionTaken')}</Text>
        {open && news.length ? <div data-testid="web-news"><List>{news.map(line => <li key={line}>{line}</li>)}</List></div> : null}
        <WindowFoot plain away={news.length ? <QuietButton aria-expanded={open} onClick={() => setOpen(v => !v)}>{t('app.whatsNew')}</QuietButton> : null}>
          {available ? <Button variant="main" compact disabled={hasFiles} onClick={() => reload(available.id, 'pressed')}>{t('app.error.reload')}</Button>
            : <Button variant="main" compact onClick={done}>{t('app.gotIt')}</Button>}
        </WindowFoot>
      </div>
    </Cluster>
  </div>
}
