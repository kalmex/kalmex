// Log in, or sign up (the sign-up screen creates the account and the business). A wrong password keeps
// the email and says so; an unconfirmed address can get its link again;
// after logging in the person goes back to the page they asked for (?next=).
// Build S112: the page is the orb (hud/entrance/OrbGate.jsx); the form lives inside it, and a log-in that
// goes through folds into the orb before the main view's entrance sequence takes over.
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { Button, Field, Cluster, Hint, Title } from '@kalmex/ui/react'
import { useKalmex } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { useEntry } from '../auth/useEntry.js'
import { readPasswordPause, rememberPasswordPause, forgetPasswordPause } from '../auth/passwordPause.js'
import { Labelled, LanguageSwitch, Loading, Problems, useFocusFirstInvalid, EMAIL_RE } from '../ui/pieces.jsx'
import { refusal, refusalOf } from '../backend/refusal.js'
import { safeNext } from '../routes/returnTo.js'
import { SocialButtons } from './SocialSignIn.jsx'
import OrbGate from '../../hud/entrance/OrbGate.jsx'
import { holdGuestRedirect } from '../../hud/entrance/entrance.js'
import { beginHandOver } from '../../hud/entrance/handover.js'

const normalizeEmail = (email) => email.trim().toLowerCase()
const clock = () => performance.now()

export default function Login() {
  const { t, i18n } = useTranslation()
  const { auth, ended } = useAuth()
  const { toast } = useKalmex()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const next = safeNext(params.get('next'), '')
  const formRef = useRef(null)
  const { entry } = useEntry()
  const location = useLocation()
  const [email, setEmail] = useState(() => location.state?.email || readPasswordPause())
  const address = normalizeEmail(email)
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [problems, setProblems] = useState([])
  const [invalid, setInvalid] = useState({})
  const [unconfirmed, setUnconfirmed] = useState(false)
  const [tries, setTries] = useState(0)
  const [folding, setFolding] = useState(false)      // the log-in went through: the form folds into the orb
  const [pause, setPause] = useState(null)
  const [now, setNow] = useState(clock)
  const lookup = useRef(null)
  const seconds = pause?.email === address ? Math.max(0, Math.ceil((pause.until - now) / 1000)) : 0
  useFocusFirstInvalid(formRef, tries)

  const refresh = useCallback((target) => {
    if (!EMAIL_RE.test(target)) return
    lookup.current?.abort()
    const request = new AbortController()
    lookup.current = request
    auth.passwordStatus({ email: target, signal: request.signal }).then((state) => {
      if (request.signal.aborted || state?.retryAfterSeconds == null) return
      const received = clock()
      setNow(received)
      const until = received + state.retryAfterSeconds * 1000
      setPause((prior) => state.retryAfterSeconds > 0 ? {
        email: target, until,
        announced: prior?.email === target ? prior.announced : state.retryAfterSeconds,
      } : null)
      if (state.retryAfterSeconds > 0) {
        rememberPasswordPause(target)
        setProblems([])
      } else if (readPasswordPause() === target) {
        forgetPasswordPause()
      }
    })
  }, [auth])

  useEffect(() => {
    const timer = setTimeout(() => refresh(address), 250)
    return () => {
      clearTimeout(timer)
      lookup.current?.abort()
    }
  }, [address, refresh])

  useEffect(() => {
    if (pause?.email !== address) return
    if (seconds === 0) {
      setPause(null)
      refresh(address)
      return
    }
    const timer = setTimeout(() => setNow(clock()), pause.until - clock() - (seconds - 1) * 1000)
    return () => clearTimeout(timer)
  }, [address, now, pause, refresh, seconds])

  function editEmail(value) {
    if (normalizeEmail(value) !== address) {
      setProblems([])
      lookup.current?.abort()
    }
    setEmail(value)
  }

  async function submit(e) {
    e.preventDefault()
    if (busy || (pause?.email === address && pause.until > clock())) return
    const bad = {}, list = []
    if (!EMAIL_RE.test(email.trim())) { bad.email = true; list.push(refusal(t, 'auth.validate.email')) }
    if (!password) { bad.password = true; list.push(refusal(t, 'auth.validate.password')) }
    setInvalid(bad); setProblems(list); setUnconfirmed(false); setTries((n) => n + 1)
    if (list.length) return
    lookup.current?.abort()
    setBusy(true)
    // the guard on this route waits while the form folds into the orb (it lets go by itself in any case)
    holdGuestRedirect(true)
    const r = await auth.signIn({ email, password })
    lookup.current?.abort()
    setBusy(false)
    if (r.ok) {
      // the main view plays its entrance once for this log-in; its code starts loading during the fold (a phone has no HUD)
      beginHandOver()
      setFolding(true)
      return // when the fold ends the guard takes the person to ?next= or the workspace
    }
    holdGuestRedirect(false)
    if (r.retryAfterSeconds > 0) {
      const received = clock()
      const until = received + r.retryAfterSeconds * 1000
      setNow(received)
      setPause({ email: address, until, announced: r.retryAfterSeconds })
      rememberPasswordPause(address)
      setProblems([])
      setPassword('')
      return
    }
    const remaining = r.triesLeft > 0 ? refusal(t, 'auth.login.triesLeft', { count: r.triesLeft }) : null
    setProblems([r.paused ? refusal(t, 'auth.login.locked') : refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' }), remaining].filter(Boolean))
    if (r.error.code === 'wrong_password') { setPassword(''); setInvalid({ password: true }) }
    if (r.error.code === 'invalid_email') setInvalid({ email: true })
    if (r.error.code === 'email_not_confirmed') setUnconfirmed(true)
    setTries((n) => n + 1)
  }

  async function resend() {
    const r = await auth.resendConfirmation({ email })
    if (r.ok) toast(t('auth.check.resent'))
    else setProblems([refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' })])
  }

  const digits = new Intl.NumberFormat(i18n.language, { useGrouping: false })
  const twoDigits = new Intl.NumberFormat(i18n.language, { useGrouping: false, minimumIntegerDigits: 2 })
  const formatTime = (value) => t('auth.login.duration', {
    minutes: digits.format(Math.floor(value / 60)), seconds: twoDigits.format(value % 60),
  })

  // an own Kalmex nobody has signed up in has nobody to log in: it opens on the page that makes the first account
  if (!entry) return <Loading />
  if (entry.first) return <Navigate to="/signup" replace />
  return (
    <OrbGate label={t('auth.login.label')} title={t('auth.login.title')} lead={ended ? t('auth.login.ended') : next ? t('auth.login.returnNote') : undefined}
      onSubmit={submit} formRef={formRef} describedBy="login-problems" busy={busy} error={problems.length ? tries : 0}
      folding={folding} onFolded={() => holdGuestRedirect(false)}
      language={<LanguageSwitch />} aside={<SocialButtons next={next} />}>
      <Labelled label={t('auth.field.email')}>
        <Field label={t('auth.field.email')} name="email" type="email" autoComplete="username" inputMode="email" autoCapitalize="none" spellCheck={false}
          value={email} onChange={(e) => editEmail(e.target.value)} aria-invalid={invalid.email ? 'true' : undefined} />
      </Labelled>
      <Labelled label={t('auth.field.password')}>
        <Field label={t('auth.field.password')} name="password" type="password" autoComplete="current-password"
          revealLabel={t('auth.showPassword')}
          value={password} onChange={(e) => setPassword(e.target.value)} aria-invalid={invalid.password ? 'true' : undefined} />
      </Labelled>
      <div data-orb-actions="">
        <Button variant="ghost" compact onClick={() => navigate('/reset')}>{t('auth.login.forgot')}</Button>
      </div>
      {seconds > 0
        ? <Hint id="login-problems" role="timer" aria-live="off">{t('auth.login.lockCountdown', { time: formatTime(seconds) })}</Hint>
        : <Problems key={tries} id="login-problems" items={problems} />}
      <Title as="span" visuallyHidden role="status">{seconds > 0 ? t('auth.login.lockCountdown', { time: formatTime(pause.announced) }) : ''}</Title>
      {unconfirmed ? <Cluster><Button variant="secondary" onClick={resend}>{t('auth.login.resend')}</Button></Cluster> : null}
      <div data-orb-submit="">
        <Button variant="main" type="submit" vanish={false} disabled={busy || folding || seconds > 0} aria-busy={busy ? 'true' : undefined}>
          {busy ? t('auth.login.busy') : t('auth.login.submit')}
        </Button>
      </div>
      {entry.signUp ? <div data-orb-signup="">
        <Hint>{t('auth.login.noAccount')}</Hint>
        <Button variant="ghost" compact onClick={() => navigate('/signup')}>{t('auth.login.create')}</Button>
      </div> : null}
    </OrbGate>
  )
}
