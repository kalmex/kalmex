// The door between "signed in" and "inside a business" (build S06's gate, as kit screens). Before the
// workspace screen renders, the business is known and set, so its first backend call already names it.
// A person with no business names one here, on the orb page of the sign-in screens: a business only ever
// comes from the sign-up form or from pressing Create (Google or Apple sign-up has no form, and it serves
// after a total erase too). While another business opens (the page reloads), nothing of the previous one stays on screen.
import { refusal, refusalOf } from '../backend/refusal.js'
import { Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Page, Section, Panel, Field, Button, Cluster, Note, List, StageBackground, Text, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { releaseOrbBridge } from '../../hud/entrance/orbBridge.js'
import { AuthScreen } from '../ui/AuthScreen.jsx'
import { useAuth } from '../auth/AuthProvider.jsx'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { Labelled, Loading, Problems, LanguageSwitch, Refusal } from '../ui/pieces.jsx'
import { TwoStepConfirm, TwoStepSetup } from '../screens/TwoStep.jsx'
import { config } from '../config.js'
import './access-notice.css'
import Setup from '../selfHost/Setup.jsx'

function Screen({ label, title, children }) {
  return (
    <>
      <StageBackground />
      <Page screen>
        <Section label={label} title={title}>{children}<LanguageSwitch /></Section>
      </Page>
    </>
  )
}

function Onboarding() {
  const { t } = useTranslation()
  const { auth } = useAuth()
  const { createBusiness, notice } = useWorkspace()
  const [name, setName] = useState('')
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState(false)
  useEffect(() => { releaseOrbBridge() }, [])       // the log-in's hand-over cover lifts: this is an orb page too
  async function submit(e) {
    e.preventDefault()
    if (!name.trim()) { setProblems([refusal(t, 'ws.gate.nameMissing')]); return }
    setBusy(true); setProblems([])
    try { await createBusiness(name) } catch (err) { setProblems([refusalOf(t, err, 'ws.gate.failed')]); setBusy(false) }
  }
  return (
    <div data-testid="no-business">
      <StageBackground />
      <AuthScreen label={t('ws.gate.welcome')} title={t('ws.gate.nameTitle')} lead={notice || t('ws.gate.nameLead')} onSubmit={submit}>
        <Labelled label={t('auth.field.business')}>
          <Field label={t('auth.field.business')} name="business" autoComplete="organization" value={name} onChange={(e) => setName(e.target.value)} />
        </Labelled>
        <Problems items={problems} />
        <WindowFoot plain away={<QuietButton onClick={() => auth.signOut()}>{t('ws.signOut')}</QuietButton>}>
          <Button variant="main" type="submit" vanish={false} disabled={busy} aria-busy={busy ? 'true' : undefined}>{busy ? t('ws.gate.creating') : t('ws.gate.create')}</Button>
        </WindowFoot>
      </AuthScreen>
    </div>
  )
}

/** The one line that says why the person sees something else now; it stays until they press the button. */
function AccessNotice() {
  const { t } = useTranslation()
  const { notice, dismissNotice } = useWorkspace()
  const line = useRef(null)
  useLayoutEffect(() => {
    if (!line.current) return undefined
    const root = document.documentElement
    const watch = new ResizeObserver(() => {
      const { height } = line.current?.getBoundingClientRect() || {}
      if (height) root.style.setProperty('--notice-room', `${Math.ceil(height)}px`) // k-guard: allow, the notice's measured height
    })
    watch.observe(line.current)
    return () => { watch.disconnect(); root.style.removeProperty('--notice-room') }
  }, [notice])
  if (!notice) return null
  return (
    <div role="status" data-testid="access-notice" ref={line}>
      <Cluster glass>
        <Text>{notice}</Text>
        <Button compact onClick={dismissNotice}>{t('ws.empty.dismiss')}</Button>
      </Cluster>
    </div>
  )
}

export function WorkspaceGate({ children }) {
  const { t } = useTranslation()
  const { auth } = useAuth()
  const { status, loadError, switching, retry, workspace } = useWorkspace()
  if (switching !== null) {
    return <Screen label={t('app.name')} title={switching ? t('ws.gate.opening', { name: switching }) : t('ws.gate.openingAny')}><Note>{t('ws.gate.moment')}</Note></Screen>
  }
  if (status === 'idle' || status === 'loading') return <Loading />
  if (status === 'retrying') return <Loading retrying />
  if (status === 'error') {
    return (
      <Screen label={t('app.error.label')} title={t('ws.gate.unreachableTitle')}>
        <Panel>
          <Refusal value={refusal(t, 'ws.gate.unreachableBody')} look="text" />
          <Note>{t('ws.gate.unreachableTry')}</Note>
          <List>
            <li>{t('ws.gate.unreachableStep1')}</li>
            <li>{t('ws.gate.unreachableStep2')}</li>
            <li>{t('ws.gate.unreachableStep3')}</li>
          </List>
          {loadError ? <Refusal value={refusalOf(t, loadError, 'refusal.fallback.workspaceLoad')} look="hint" /> : null}
          <WindowFoot plain away={<QuietButton onClick={() => auth.signOut()}>{t('ws.signOut')}</QuietButton>}>
            <Button variant="main" vanish={false} onClick={() => retry()}>{t('ws.gate.retry')}</Button>
          </WindowFoot>
        </Panel>
      </Screen>
    )
  }
  if (status === 'onboarding') return <Onboarding />
  // feature 1.11: two-step sign-in before the business opens
  if (status === 'two-step-setup') return <TwoStepSetup />
  if (status === 'two-step-confirm') return <TwoStepConfirm />
  // another role: the screen is built again, so no part of it goes on with the rights it read before. What is being
  // written in the chat is kept above the screens (hud/chat2/chatKeep.js)
  return (
    <>
      <AccessNotice />
      <Fragment key={workspace?.role}>
        {['owner', 'admin'].includes(workspace?.role) ? <Setup>{children}</Setup> : children}
      </Fragment>
    </>
  )
}
