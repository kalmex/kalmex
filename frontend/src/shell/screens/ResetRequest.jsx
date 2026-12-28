// Forgot password: ask for a reset link. The answer is the same whether or not the address has an
// account, so nobody can use this screen to find out who uses Kalmex. Someone signed in comes here from Security to
// change the password: the same way, and Back returns them there.
import { refusal, refusalOf } from '../backend/refusal.js'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Button, Field, Cluster, Guide, GuideStep, Text, WindowFoot } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { Labelled, Loading, Problems, useFocusFirstInvalid, EMAIL_RE } from '../ui/pieces.jsx'
import { AuthScreen } from '../ui/AuthScreen.jsx'
import { useEntry } from '../auth/useEntry.js'

/** The system this browser runs on: how its terminal is opened and how a line is pasted there. */
function system() {
  const name = String(globalThis.navigator?.userAgentData?.platform || globalThis.navigator?.platform || '')
  return /mac/i.test(name) ? 'mac' : /linux/i.test(name) ? 'linux' : 'windows'
}

export default function ResetRequest() {
  const { t } = useTranslation()
  const { auth, status } = useAuth()
  const navigate = useNavigate()
  const formRef = useRef(null)
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [sent, setSent] = useState(false)
  const [copied, setCopied] = useState(false)
  const [problems, setProblems] = useState([])
  const [invalid, setInvalid] = useState(false)
  const [tries, setTries] = useState(0)
  const { entry } = useEntry()
  useFocusFirstInvalid(formRef, tries)

  async function submit(e) {
    e.preventDefault()
    if (busy) return
    setTries((n) => n + 1)
    if (!EMAIL_RE.test(email.trim())) { setInvalid(true); setProblems([refusal(t, 'auth.validate.email')]); return }
    setInvalid(false); setProblems([])
    setBusy(true)
    const r = await auth.requestReset({ email })
    setBusy(false)
    if (!r.ok) { setProblems([refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' })]); return }
    setSent(true)
  }

  const inside = status === 'in'
  const goBack = () => navigate(inside ? -1 : '/login'), backWord = t(inside ? 'kit.window.back' : 'auth.reset.back')
  const back = <Cluster><Button variant="ghost" onClick={goBack}>{backWord}</Button></Cluster>
  if (!entry) return <Loading />
  if (!entry.resetMail && entry.resetCommand) {
    return (
      <AuthScreen label={t('auth.reset.label')} title={t('auth.reset.terminalTitle')}>
        <Guide>
          <GuideStep text={t('auth.reset.step.copy')}>
            <div data-reset-command="">
              <Field label={t('auth.reset.command')} name="reset-command" readOnly value={entry.resetCommand} onFocus={(e) => e.target.select()} />
              <Button variant="secondary" onClick={async () => {
                try { await navigator.clipboard.writeText(entry.resetCommand); setCopied(true) } catch { /* it stands there to be marked by hand */ }
              }}>{t(copied ? 'ws.conn.setup.copied' : 'ws.conn.setup.copy')}</Button>
            </div>
          </GuideStep>
          <GuideStep text={t(`auth.reset.step.open.${system()}`)} />
          <GuideStep text={t(`auth.reset.step.paste.${system()}`)} />
          <GuideStep text={t('auth.reset.step.type')} />
          <GuideStep text={t('auth.reset.step.login')} />
        </Guide>
        <WindowFoot plain>
          <Button variant="main" vanish={false} onClick={goBack}>{backWord}</Button>
        </WindowFoot>
      </AuthScreen>
    )
  }
  if (!entry.resetMail) {
    return (
      <AuthScreen label={t('auth.reset.label')} title={t('auth.reset.noMailTitle')} aside={back}>
        <Text>{t('auth.reset.noMailBody')}</Text>
        <Text>{t('auth.reset.noMailWindows', { command: '.\\kalmex.cmd reset-password' })}</Text>
        <Text>{t('auth.reset.noMailOther', { command: 'sh ./kalmex reset-password' })}</Text>
      </AuthScreen>
    )
  }
  if (sent) {
    return (
      <AuthScreen label={t('auth.reset.label')} title={t('auth.reset.sentTitle')} aside={back}>
        <div role="status"><Text>{t('auth.reset.sentBody', { email: email.trim() })}</Text></div>
      </AuthScreen>
    )
  }
  return (
    <AuthScreen label={t('auth.reset.label')} title={t('auth.reset.title')} lead={t('auth.reset.lead')} aside={back}
      onSubmit={submit} formRef={formRef} describedBy="reset-problems">
      <Labelled label={t('auth.field.email')}>
        <Field label={t('auth.field.email')} name="email" type="email" autoComplete="email" inputMode="email" autoCapitalize="none" spellCheck={false}
          value={email} onChange={(e) => setEmail(e.target.value)} aria-invalid={invalid ? 'true' : undefined} />
      </Labelled>
      <Problems key={tries} id="reset-problems" items={problems} />
      <Cluster>
        <Button variant="main" type="submit" vanish={false} disabled={busy} aria-busy={busy ? 'true' : undefined}>
          {busy ? t('auth.reset.busy') : t('auth.reset.submit')}
        </Button>
      </Cluster>
    </AuthScreen>
  )
}
