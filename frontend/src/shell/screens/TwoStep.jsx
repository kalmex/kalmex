// Two-step sign-in, as kit screens:
//   <TwoStepSetup>    an authenticator app (a QR picture and the key to type) or a passkey, then ten
//                     recovery codes shown once. Owners and admins of a business that requires it cannot go
//                     past this screen without it; members reach the same steps from the Security window.
//   <TwoStepConfirm>  a later sign-in: the code from the app, the passkey, or a recovery code.
// The steps run against the sign-in service (auth.twoStep, authClient.js); the codes come from the backend.
import { refusal, refusalOf } from '../backend/refusal.js'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, Panel, Text, Hint, Note, Field, CodeField, Button, Cluster, Stack, Label, Table, TableRow, StageBackground, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { releaseOrbBridge } from '../../hud/entrance/orbBridge.js'
import { useWorkspace } from '../workspace/WorkspaceProvider.jsx'
import { Labelled, Problems } from '../ui/pieces.jsx'
import { AuthScreen } from '../ui/AuthScreen.jsx'
import { groupSecret } from '../account/accountSecurity.js'

function Screen({ label, title, children }) {
  // a log-in that needs its second step stops here: the orb page is back, so the hand-over's cover lifts
  useEffect(() => { releaseOrbBridge() }, [])
  return (
    <>
      <StageBackground />
      <AuthScreen label={label} title={title}>{children}</AuthScreen>
    </>
  )
}

// a factor's stored name only needs to be unique; the screens show its kind and when it was added instead
const stamp = () => new Date().toISOString()

/** Ten recovery codes in two columns (they fit a phone), Copy and "I saved them". */
export function RecoveryCodes({ codes, onDone }) {
  const { t } = useTranslation()
  async function copy() {
    try { await navigator.clipboard.writeText(codes.join('\n')) } catch { /* the codes stay on screen to write down */ }
  }
  const pairs = []
  for (let i = 0; i < codes.length; i += 2) pairs.push([codes[i], codes[i + 1] || ''])
  return (
    <div data-testid="recovery-codes">
      <Text>{t('sec.codes.lead')}</Text>
      <div role="region" aria-label={t('sec.codes.title')}>
        <Label>{t('sec.codes.title')}</Label>
        <Table cols="minmax(0, 1fr) minmax(0, 1fr)" stack={false} label={t('sec.codes.title')}>
          {pairs.map(([a, b]) => <TableRow key={a}><Data of="person">{a}</Data><Data of="person">{b}</Data></TableRow>)}
        </Table>
      </div>
      <Hint>{t('sec.codes.once')}</Hint>
      <WindowFoot plain away={<QuietButton onClick={copy}>{t('sec.codes.copy')}</QuietButton>}>
        <Button variant="main" vanish={false} onClick={onDone}>{t('sec.codes.saved')}</Button>
      </WindowFoot>
    </div>
  )
}

/** The steps themselves (used by the setup screen and by the Security window). */
// hasWay: the person already has a way in, so adding another one finishes without new recovery codes (the old
// ones keep working; new codes come only from "Make new recovery codes", which asks first)
export function TwoStepSteps({ onDone, onCancel, required = false, hasWay = false }) {
  const { t } = useTranslation()
  const { auth } = useAuth()
  const { client } = useWorkspace()
  const [step, setStep] = useState('choose')          // choose | code | codes
  const [enrolment, setEnrolment] = useState(null)
  const [codes, setCodes] = useState([])
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState(false)
  const [tries, setTries] = useState(0)
  const passkeys = auth.twoStep.passkeysWork()

  const say = (r) => { setProblems([refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' })]); setTries((n) => n + 1) }
  async function codesNext() {
    try { setCodes(await client.recoveryCodes()); setStep('codes'); return true } catch (e) { setProblems([refusalOf(t, e, 'refusal.fallback.recoveryCodes')]); return false }
  }
  async function useApp() {
    setBusy(true); setProblems([])
    const r = await auth.twoStep.enrollCode(`${t('sec.factor.app')} ${stamp()}`)
    setBusy(false)
    if (!r.ok) return say(r)
    setEnrolment(r); setStep('code')
  }
  async function usePasskey() {
    setBusy(true); setProblems([])
    const r = await auth.twoStep.addPasskey(`${t('sec.factor.passkey')} ${stamp()}`)
    setBusy(false)
    if (!r.ok) return say(r)
    if (hasWay) { onDone(); return }
    await codesNext()
  }
  async function confirm(code) {
    setBusy(true); setProblems([])
    const r = await auth.twoStep.confirmCode(enrolment.factorId, code)
    setBusy(false)
    if (!r.ok) { say(r); return false }
    if (hasWay) { onDone(); return true }
    return codesNext()
  }
  if (step === 'codes') return <RecoveryCodes codes={codes} onDone={onDone} />
  if (step === 'code') {
    return (
      <Stack as="section" aria-label={t('sec.setup.appTitle')}>
        <Text>{t('sec.setup.scan')}</Text>
        {enrolment.qr ? <div><img src={enrolment.qr} alt={t('sec.setup.qrAlt')} width="148" height="148" /></div> : null}
        <Hint>{t('sec.setup.key')}</Hint>
        <Text><Data data-testid="totp-secret" of="person">{groupSecret(enrolment.secret)}</Data></Text>
        <Labelled label={t('sec.field.code')}>
          <CodeField label={t('sec.field.code')} onCode={confirm} />
        </Labelled>
        <Problems key={tries} items={problems} />
        <Cluster>
          <Button variant="ghost" onClick={() => { setStep('choose'); setProblems([]) }}>{t('sec.setup.back')}</Button>
        </Cluster>
      </Stack>
    )
  }
  return (
    <div>
      <Text>{required ? t('sec.setup.leadRequired') : t('sec.setup.lead')}</Text>
      <WindowFoot plain away={passkeys ? <QuietButton disabled={busy} onClick={usePasskey}>{t('sec.setup.usePasskey')}</QuietButton> : null}>
        <Button variant="main" vanish={false} disabled={busy} onClick={useApp}>{t('sec.setup.useApp')}</Button>
      </WindowFoot>
      {!passkeys ? <Note>{t('sec.setup.noPasskeys')}</Note> : null}
      <Problems key={tries} items={problems} />
      {onCancel ? <Cluster><Button variant="ghost" onClick={onCancel}>{t('sec.setup.cancel')}</Button></Cluster> : null}
    </div>
  )
}

export function TwoStepSetup() {
  const { t } = useTranslation()
  const { auth } = useAuth()
  const { retry } = useWorkspace()
  return (
    <Screen label={t('sec.setup.label')} title={t('sec.setup.title')}>
      <Panel>
        <TwoStepSteps required onDone={() => retry()} />
        <Cluster><Button variant="ghost" onClick={() => auth.signOut()}>{t('ws.signOut')}</Button></Cluster>
      </Panel>
    </Screen>
  )
}

export function TwoStepConfirm() {
  const { t } = useTranslation()
  const { auth } = useAuth()
  const { retry } = useWorkspace()
  const [factors, setFactors] = useState(null)
  const asked = useRef(false)
  useEffect(() => {
    if (asked.current) return
    asked.current = true
    auth.twoStep.level().then((r) => setFactors(r.ok ? r.factors : []))
  }, [auth])
  return (
    <Screen label={t('sec.confirm.label')} title={t('sec.confirm.title')}>
      <Panel>
        {factors === null ? <Note>{t('app.loading')}</Note> : null}
        <TwoStepChallenge factors={factors || []} onVerified={retry} />
      </Panel>
    </Screen>
  )
}

export function TwoStepChallenge({ factors, onVerified, onExit, onSessionEnded, reset = false }) {
  const { t } = useTranslation()
  const { auth } = useAuth()
  const { client } = useWorkspace()
  const [recovery, setRecovery] = useState(false)
  const [spare, setSpare] = useState('')
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState(false)
  const [tries, setTries] = useState(0)
  const app = factors.find((f) => f.type === 'totp')
  const passkey = factors.find((f) => f.type === 'webauthn')
  const say = (r) => {
    if (onSessionEnded && r.error?.code === 'session_missing') { onSessionEnded(); return }
    setProblems([refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' })])
    setTries((n) => n + 1)
  }

  async function confirm(code) {
    setBusy(true); setProblems([])
    const r = await auth.twoStep.confirmCode(app.id, code)
    if (r.ok) onVerified()
    else say(r)
    setBusy(false)
    return r.ok
  }
  async function withPasskey() {
    if (busy) return
    setBusy(true); setProblems([])
    const r = await auth.twoStep.usePasskey(passkey.id)
    if (r.ok) onVerified()
    else say(r)
    setBusy(false)
  }
  async function useSpare(e) {
    e.preventDefault()
    if (busy) return
    if (!spare.trim()) { setProblems([refusal(t, 'sec.confirm.enterRecovery')]); setTries((n) => n + 1); return }
    setBusy(true); setProblems([])
    try {
      await client.recover(spare)
      onVerified()
    } catch (err) {
      if (onSessionEnded && err.code === 'session_ended') { onSessionEnded(); return }
      setProblems([refusalOf(t, err, 'refusal.fallback.recover')])
      setTries((n) => n + 1)
    } finally {
      setSpare('')
      setBusy(false)
    }
  }
  function switchMethod(useRecovery) {
    setRecovery(useRecovery)
    setSpare('')
    setProblems([])
  }

  return (
    <>
      {app && !recovery ? (
        <Stack as="section" aria-label={t('sec.confirm.title')}>
          <Text>{t('sec.confirm.lead')}</Text>
          <Labelled label={t('sec.field.code')}>
            <CodeField label={t('sec.field.code')} autoFocus onCode={confirm} />
          </Labelled>
          <Problems key={tries} items={problems} />
        </Stack>
      ) : null}
      {passkey && !recovery ? (
        <Cluster>
          <Button variant={app ? 'secondary' : 'main'} vanish={false} disabled={busy} onClick={withPasskey}>{t('sec.confirm.passkey')}</Button>
        </Cluster>
      ) : null}
      {recovery ? (
        <form onSubmit={useSpare} noValidate aria-label={t('sec.confirm.recovery')}>
          <Stack>
            <Hint>{t('sec.confirm.recoveryLead')}</Hint>
            <Labelled label={t('sec.field.recovery')}>
              <Field label={t('sec.field.recovery')} name="recovery-code" type="password" autoComplete="off" spellCheck={false} value={spare} onChange={(e) => setSpare(e.target.value)} />
            </Labelled>
            <WindowFoot plain away={app || passkey ? <QuietButton disabled={busy} onClick={() => switchMethod(false)}>
                {app ? t('sec.confirm.backToApp') : t('sec.confirm.backToPasskey')}
              </QuietButton> : null}>
              <Button variant={reset ? 'main' : 'secondary'} type="submit" disabled={busy}>{t('sec.confirm.useRecovery')}</Button>
            </WindowFoot>
          </Stack>
        </form>
      ) : (
        <Cluster><Button variant="ghost" disabled={busy} onClick={() => switchMethod(true)}>
          {reset ? t('auth.newPassword.useRecovery') : t('sec.confirm.lost')}
        </Button></Cluster>
      )}
      {app && !recovery ? null : <Problems key={tries} items={problems} />}
      <Cluster><Button variant="ghost" disabled={busy} onClick={onExit || (() => auth.signOut())}>{t('ws.signOut')}</Button></Cluster>
    </>
  )
}
