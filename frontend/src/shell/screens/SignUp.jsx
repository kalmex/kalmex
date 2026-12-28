// Sign up collects name, business, email and password. The browser zone may suggest a country.
// The first business gets its starting settings from the backend. Email confirmation follows sign-up.
import { refusal, refusalOf } from '../backend/refusal.js'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Button, Cluster, Field, Text } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { Labelled, Loading, Problems, useFocusFirstInvalid, EMAIL_RE } from '../ui/pieces.jsx'
import { NewPassword, longEnough, passwordRule } from '../auth/NewPassword.jsx'
import { AuthScreen } from '../ui/AuthScreen.jsx'
import { detectPlace } from '../workspace/regions.js'
import { rememberPendingEmail } from './pendingEmail.js'
import { SocialButtons } from './SocialSignIn.jsx'
import { useEntry } from '../auth/useEntry.js'

export default function SignUp() {
  const { t, i18n } = useTranslation()
  const { auth } = useAuth()
  const navigate = useNavigate()
  const formRef = useRef(null)
  const [form, setForm] = useState({ name: '', business: '', email: '', password: '' })
  const [country] = useState(() => detectPlace().country)
  const [busy, setBusy] = useState(false)
  const [problems, setProblems] = useState([])
  const [invalid, setInvalid] = useState({})
  const [tries, setTries] = useState(0)
  const { entry, ask } = useEntry()
  useFocusFirstInvalid(formRef, tries)

  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }))

  async function submit(e) {
    e.preventDefault()
    if (busy) return
    const bad = {}
    const list = []
    if (!form.name.trim()) { bad.name = true; list.push(refusal(t, 'auth.validate.name')) }
    if (!form.business.trim()) { bad.business = true; list.push(refusal(t, 'auth.validate.business')) }
    if (!EMAIL_RE.test(form.email.trim())) { bad.email = true; list.push(refusal(t, 'auth.validate.email')) }
    if (!longEnough(form.password)) { bad.password = true; list.push(refusal(t, 'auth.validate.passwordLength', passwordRule)) }
    setInvalid(bad)
    setProblems(list)
    setTries((n) => n + 1)
    if (list.length) return
    setBusy(true)
    const r = await auth.signUp({ email: form.email, password: form.password, name: form.name.trim(), business: form.business.trim(), country, language: i18n.language })
    setBusy(false)
    if (!r.ok) {
      if (!(await ask()).signUp) return      // somebody else made the one account a moment ago: the screen says so
      setProblems([refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth', vars: passwordRule })])
      if (r.error.code === 'invalid_email') setInvalid({ email: true })
      if (r.error.code === 'weak_password' || r.error.code === 'leaked_password') setInvalid({ password: true })
      setTries((n) => n + 1)
      return
    }
    rememberPendingEmail(form.email.trim())
    if (!r.needsConfirmation) { navigate('/', { replace: true }); return }
    navigate('/check-email', { replace: true, state: { email: form.email.trim() } })
  }

  if (!entry) return <Loading />
  if (!entry.signUp) {
    return (
      <AuthScreen label={t('auth.signup.label')} title={t('auth.signup.closedTitle')}>
        <Text>{t('auth.signup.closedBody')}</Text>
        <Cluster><Button variant="main" vanish={false} onClick={() => navigate('/login')}>{t('auth.login.submit')}</Button></Cluster>
      </AuthScreen>
    )
  }
  return (
    <AuthScreen label={t('auth.signup.label')} title={t('auth.signup.title')} lead={t('auth.signup.lead')}
      onSubmit={submit} formRef={formRef} describedBy="signup-problems"
      aside={<SocialButtons>{entry.first ? null : <Button variant="ghost" onClick={() => navigate('/login')}>{t('auth.signup.haveAccount')}</Button>}</SocialButtons>}>
        <div data-orb-fields="">
          <Labelled label={t('auth.field.name')}>
            <Field label={t('auth.field.name')} name="name" autoComplete="name" value={form.name} onChange={set('name')} aria-invalid={invalid.name ? 'true' : undefined} />
          </Labelled>
          <Labelled label={t('auth.field.business')}>
            <Field label={t('auth.field.business')} name="business" autoComplete="organization" value={form.business} onChange={set('business')} aria-invalid={invalid.business ? 'true' : undefined} />
          </Labelled>
          <Labelled label={t('auth.field.email')}>
            <Field label={t('auth.field.email')} name="email" type="email" autoComplete="email" inputMode="email" autoCapitalize="none" spellCheck={false}
              value={form.email} onChange={set('email')} aria-invalid={invalid.email ? 'true' : undefined} />
          </Labelled>
          <NewPassword label={t('auth.field.password')} value={form.password} invalid={invalid.password}
            hintId="signup-password-hint" onChange={e => {
              set('password')(e)
              if (invalid.password) {
                setInvalid(old => ({ ...old, password: false }))
                setProblems(problems.slice(0, -1))
              }
            }} />
        </div>
        <Problems key={tries} id="signup-problems" items={problems} />
        <div data-orb-submit="">
          <Button variant="main" type="submit" vanish={false} disabled={busy} aria-busy={busy ? 'true' : undefined}>
            {busy ? t('auth.signup.busy') : t('auth.signup.submit')}
          </Button>
        </div>
    </AuthScreen>
  )
}
