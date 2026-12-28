// The welcome a new person lands on, kept light (the kit's rule: a state and one action first, the rest
// behind More): a kit window named after the workspace, one short line, the one main action and Got it;
// More tells what Kalmex does, which country the workspace is set up for, and when it was made.
// It shows once per person and never after a chat: the first time it shows is recorded in the person's own
// preferences (the backend, not only this browser), so it never comes back on any device.
// The HUD places it in its window column; the phone shows it above the chat.
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router-dom'
import { Window, Text, Button, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { useKalmex } from '@kalmex/ui/react'
import { useWorkspace } from './WorkspaceProvider.jsx'

/** Whether the welcome is still due for this person (null while unknown), and how to record it as seen. It is
 *  due only while the person has not seen it and has no chat yet (S14 round 6: "Your workspace is ready. Talk to
 *  Kalmex to begin." is never said after a chat); the first time it shows it is recorded as seen, so a reload, a
 *  new tab or another device never shows it again. */
export function useWelcome() {
  const { settings: client, backend } = useWorkspace()
  const [due, setDue] = useState(null)
  useEffect(() => {
    let alive = true
    const chatted = backend
      ? backend.json('/history/threads?scope=all&offset=0&limit=1').then((p) => !!(p && (p.threads || []).length)).catch(() => false)
      : Promise.resolve(false)
    Promise.all([client.preferences().catch(() => null), chatted]).then(([p, hasChat]) => {
      if (!alive) return
      const seenBefore = !!(p && p.layout && p.layout.welcome && p.layout.welcome.seen)
      if (hasChat && !seenBefore) client.savePreferences({ layout: { welcome: { seen: 1 } } }).catch(() => {})
      setDue(!seenBefore && !hasChat)
    })
    return () => { alive = false }
  }, [client, backend])
  const record = useCallback(() => client.savePreferences({ layout: { welcome: { seen: 1 } } }).catch(() => {}), [client])
  // shown once: recorded the moment it appears, and it stays on screen for this visit
  useEffect(() => { if (due) record() }, [due, record])
  const seen = useCallback(() => { setDue(false); record() }, [record])
  return { due, seen }
}

export function EmptyWorkspaceWindow({ onStart, phone = false }) {
  const { t } = useTranslation()
  const { workspace, formats } = useWorkspace()
  const { due, seen } = useWelcome()
  if (!workspace || !due) return null
  const more = [
    t('ws.empty.body'),
    formats.countryName(formats.country) && t('ws.empty.region', { country: formats.countryName(formats.country) }),
    workspace.createdAt ? t('ws.created', { date: formats.date(workspace.createdAt) }) : ''
  ].filter(Boolean).join(' ')
  return (
    <div data-testid="empty-workspace">
      <Window id="workspace" title={workspace.name} titleData="business" more={more} onClose={seen}>
        <Text>{t('ws.empty.line')}</Text>
        <WindowFoot plain away={<QuietButton onClick={seen}>{t('ws.empty.dismiss')}</QuietButton>}>
          {!phone ? <Button variant="main" onClick={() => { seen(); onStart() }}>{t('ws.empty.start')}</Button> : null}
        </WindowFoot>
      </Window>
    </div>
  )
}

/** Show a notice handed over by the screen before (email confirmed, password changed) once this screen is up. */
export function useArrivalNotice() {
  const { t } = useTranslation()
  const { toast } = useKalmex()
  const location = useLocation()
  const navigate = useNavigate()
  const notice = location.state && location.state.notice
  const shown = useRef('')
  useEffect(() => {
    if (!notice || shown.current === location.key) return
    shown.current = location.key                       // once, even when React runs the effect twice
    toast(t(notice))
    navigate(location.pathname + location.search, { replace: true, state: null })
  }, [notice]) // eslint-disable-line react-hooks/exhaustive-deps
}
