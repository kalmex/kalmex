// After sign-up: a button and a 6-digit code are in the person's inbox. The code is typed here. They can send it again from here; when no mail can
// go out right now (the mail service's hourly limit), the page says so instead of staying quiet.
import { refusal, refusalOf } from '../backend/refusal.js'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router-dom'
import { Button, CodeField, Text, Note, QuietButton } from '@kalmex/ui/react'
import { useKalmex } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { Labelled, Problems } from '../ui/pieces.jsx'
import { AuthScreen } from '../ui/AuthScreen.jsx'
import { pendingEmail, forgetPendingEmail } from './pendingEmail.js'

export default function CheckEmail() {
  const { t } = useTranslation()
  const { auth } = useAuth()
  const { toast } = useKalmex()
  const navigate = useNavigate()
  const location = useLocation()
  const email = location.state?.email || pendingEmail()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const [sentAgain, setSentAgain] = useState(false)
  const [tries, setTries] = useState(0)

  // A returning tab may have missed the sign-in notification. Only use a real session.
  useEffect(() => {
    let active = true
    const resume = async () => {
      const { session } = await auth.getSession()
      if (!active || !email || session?.user?.email?.toLowerCase() !== email.toLowerCase()) return
      forgetPendingEmail()
      navigate('/', { replace: true })
    }
    window.addEventListener('focus', resume)
    window.addEventListener('storage', resume)
    return () => {
      active = false
      window.removeEventListener('focus', resume)
      window.removeEventListener('storage', resume)
    }
  }, [auth, email, navigate])

  async function confirm(code) {
    setProblem('')
    setBusy(true)
    const r = await auth.confirmCode({ email, code })
    if (!r.ok) {
      setBusy(false)
      setTries((n) => n + 1)
      if (r.error.code === 'link_expired') setProblem(refusal(t, 'auth.check.codeWrong'))
      else setProblem(refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' }))
      return false
    }
    forgetPendingEmail()
    navigate('/', { replace: true, state: { notice: 'auth.confirm.done' } })
    return true
  }

  async function resend() {
    if (!email || busy) return
    setBusy(true)
    const r = await auth.resendConfirmation({ email })
    setBusy(false)
    setTries((n) => n + 1)
    if (!r.ok) { setProblem(refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' })); return }
    setProblem('')
    setSentAgain(true)
    toast(t('auth.check.resent'))
  }

  const other = () => { forgetPendingEmail(); navigate('/signup', { replace: true }) }
  return (
    <AuthScreen label={t('auth.check.label')} title={t('auth.check.title')} onSubmit={email ? (e) => e.preventDefault() : undefined} describedBy="check-problems" busy={busy}>
      <Text>{t('auth.check.body', { email: email || '...' })}</Text>
      {email ? <Labelled label={t('auth.check.code')}>
        <CodeField label={t('auth.check.code')} autoFocus onCode={confirm} />
      </Labelled> : null}
      <Problems key={tries} id="check-problems" items={[problem]} />
      <Note>{sentAgain && !problem ? t('auth.check.resentNote') : t('auth.check.spam')}</Note>
      <div data-orb-submit="">
        {email ? <Button variant="secondary" onClick={resend} disabled={busy}>{t('auth.check.resend')}</Button> : null}
        <QuietButton onClick={() => navigate('/login', { state: { email } })}>{t('auth.check.back')}</QuietButton>
        <QuietButton onClick={other}>{t('auth.check.change')}</QuietButton>
      </div>
    </AuthScreen>
  )
}
