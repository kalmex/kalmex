import { useEffect, useState } from 'react'
import { entranceArmed, readEntranceCheck } from '../../../hud/entrance/entrance.js'
import { useWorkspace } from '../WorkspaceProvider.jsx'
import { Button, WindowLayer, QuietButton } from '@kalmex/ui/react'
import { useTranslation } from 'react-i18next'
import { WelcomeWindow } from './WelcomeWindow.jsx'
import { EmptyWorkspaceWindow as Welcome, useWelcome } from '../EmptyWorkspace.jsx'
export { useArrivalNotice } from '../EmptyWorkspace.jsx'

// Mount the once-only welcome after automatic checks have had their turn.
export function AfterCheck({ children }) {
  const { workspace } = useWorkspace()
  const [ready, setReady] = useState(false)
  useEffect(() => {
    let timer
    function check() {
      if (entranceArmed() || readEntranceCheck()?.workspaceId === workspace.id) {
        timer = setTimeout(check, 250)
      } else setReady(true)
    }
    check()
    return () => clearTimeout(timer)
  }, [workspace.id])
  return ready ? children : null
}

// The desktop can open a blank conversation before the welcome. A thread
// suppresses the chat introduction, but it does not acknowledge a region.
function FirstVisit(props) {
  const { settings, workspace } = useWorkspace()
  const [first, setFirst] = useState(null)
  useEffect(() => {
    let active = true
    settings.preferences().then(p => {
      if (active) setFirst(workspace.role === 'owner' && !p?.layout?.welcome?.seen)
    }).catch(() => { if (active) setFirst(false) })
    return () => { active = false }
  }, [settings, workspace.role])
  if (first === null) return null
  return first ? <FirstWelcome {...props} /> : <Welcome {...props} />
}

function FirstWelcome({ onStart, phone }) {
  const { workspace } = useWorkspace()
  const { due, seen } = useWelcome()
  const { t } = useTranslation()
  const [closed, setClosed] = useState(false)
  function dismiss() { setClosed(true); seen() }
  if (closed || due === null) return null
  const starts = due && !phone          // with a first chat to start, "Got it" is the quiet way out; without one it is the press
  return <div data-testid="empty-workspace">
    <WelcomeWindow id="workspace" title={workspace.name} titleData="business" onClose={dismiss} more={t('ws.empty.body')}
      away={starts ? <QuietButton onClick={dismiss}>{t('ws.empty.dismiss')}</QuietButton> : null}>
      <Button variant="main" onClick={starts ? () => { dismiss(); onStart() } : dismiss}>{t(starts ? 'ws.empty.start' : 'ws.empty.dismiss')}</Button>
    </WelcomeWindow>
  </div>
}

function PhoneArrival() {
  const { due, seen } = useWelcome()
  const { workspace } = useWorkspace()
  const { t } = useTranslation()
  return due && <WindowLayer><WelcomeWindow id="workspace" title={workspace.name} titleData="business" onClose={seen}>
    <Button variant="main" onClick={seen}>{t('ws.empty.dismiss')}</Button>
  </WelcomeWindow></WindowLayer>
}

/** The same welcome over the deck, where a phone starts. */
export const PhoneWelcome = () => <AfterCheck><PhoneArrival /></AfterCheck>

export function EmptyWorkspaceWindow(props) {
  return <AfterCheck><FirstVisit {...props} /></AfterCheck>
}
