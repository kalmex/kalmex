// The email link opens a recovery session. Its assurance determines which step comes next.
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Button, Cluster, Text, Hint } from '@kalmex/ui/react'
import { sessionIdOf } from '../account/accountSecurity.js'
import { useAuth } from '../auth/AuthProvider.jsx'
import { refusal, refusalOf } from '../backend/refusal.js'
import { Problems, useFocusFirstInvalid } from '../ui/pieces.jsx'
import { NewPassword, longEnough, passwordRule } from '../auth/NewPassword.jsx'
import { AuthScreen } from '../ui/AuthScreen.jsx'
import { useWorkspace } from '../workspace/WorkspaceProvider.jsx'
import { TwoStepChallenge } from './TwoStep.jsx'

function readLink() {
  const q = new URLSearchParams(location.search)
  const h = new URLSearchParams(location.hash.replace(/^#/, ''))
  return {
    tokenHash: q.get('token_hash') || '',
    hashError: h.has('error_code') || h.has('error'),
    hashSession: h.get('type') === 'recovery' ? sessionIdOf(h.get('access_token')) : null
  }
}
function forgetLink() {
  if (location.search || location.hash) history.replaceState(history.state, '', location.pathname)
}

export default function ResetNew() {
  const { t } = useTranslation()
  const { auth, session } = useAuth()
  const { retry } = useWorkspace()
  const navigate = useNavigate()
  const formRef = useRef(null)
  const [link] = useState(readLink)
  const openedSession = useRef(null)
  const [state, setState] = useState(link.tokenHash || link.hashSession ? 'checking' : 'expired')
  const [factors, setFactors] = useState([])
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [problems, setProblems] = useState([])
  const [invalid, setInvalid] = useState(false)
  const [tries, setTries] = useState(0)
  const meetsLength = longEnough(password)
  useFocusFirstInvalid(formRef, tries)

  useEffect(() => {
    if (link.hashError) { forgetLink(); setState('expired'); return undefined }
    if (state !== 'checking') return undefined
    let alive = true
    function refuse(r) {
      if (['link_expired', 'session_missing'].includes(r.error.code)) {
        forgetLink()
        setState('expired')
        return
      }
      setProblems([refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' })])
      setState('failed')
    }
    async function check() {
      if (!openedSession.current) {
        const r = link.tokenHash ? await auth.openResetLink({ tokenHash: link.tokenHash }) : await auth.getSession()
        if (!alive) return
        if (r.error) { refuse(r); return }
        const id = sessionIdOf(r.session?.access_token)
        forgetLink()
        if (!id || (!link.tokenHash && id !== link.hashSession)) { setState('expired'); return }
        openedSession.current = id
      }
      const r = await auth.twoStep.level(openedSession.current)
      if (!alive) return
      if (!r.ok) { refuse(r); return }
      setFactors(r.factors)
      setState(r.next === 'aal2' && r.current !== 'aal2' ? 'challenge' : 'ready')
    }
    check()
    return () => { alive = false }
  }, [auth, link, t, state])

  function checkAgain() {
    setProblems([])
    setState('checking')
  }

  async function signOut() {
    await auth.signOut()
    navigate('/reset', { replace: true })
  }

  async function submit(e) {
    e.preventDefault()
    if (busy) return
    setTries((n) => n + 1)
    if (!meetsLength) { setInvalid(true); setProblems([refusal(t, 'auth.validate.passwordLength', passwordRule)]); return }
    setInvalid(false); setProblems([])
    setBusy(true)
    const r = await auth.setNewPassword({ password, expectedSessionId: openedSession.current })
    setBusy(false)
    if (!r.ok) {
      if (r.error.code === 'session_missing') { setPassword(''); setState('expired'); return }
      if (r.error.code === 'two_step_needed') { setPassword(''); checkAgain(); return }
      setProblems([refusalOf(t, r.error, 'auth.error.unknown', {
        source: 'auth', codes: { weak_password: 'auth.newPassword.weak' }
      })])
      if (r.error.code === 'weak_password' || r.error.code === 'leaked_password') setInvalid(true)
      return
    }
    retry()
    navigate('/', { replace: true, state: { notice: 'auth.newPassword.done' } })
  }

  const differentSession = session && openedSession.current && sessionIdOf(session.access_token) !== openedSession.current
  if (state === 'expired' || differentSession) {
    return (
      <AuthScreen label={t('auth.newPassword.label')} title={t('auth.newPassword.expiredTitle')}>
        <Text>{t('auth.newPassword.expiredBody')}</Text>
        <Cluster><Button variant="main" vanish={false} onClick={() => navigate('/reset', { replace: true })}>{t('auth.newPassword.again')}</Button></Cluster>
      </AuthScreen>
    )
  }
  if (state === 'checking' || state === 'failed') {
    return (
      <AuthScreen label={t('auth.newPassword.label')} title={t('auth.newPassword.checkTitle')}>
        {state === 'checking'
          ? <div role="status" aria-live="polite"><Hint>{t('auth.newPassword.checking')}</Hint></div>
          : <>
              <Problems items={problems} />
              <Cluster><Button variant="main" vanish={false} onClick={checkAgain}>{t('auth.tryAgain')}</Button></Cluster>
            </>}
      </AuthScreen>
    )
  }
  if (state === 'challenge') {
    return (
      <AuthScreen label={t('auth.newPassword.label')} title={t('sec.confirm.title')}>
        <TwoStepChallenge reset factors={factors} onVerified={checkAgain} onExit={signOut} onSessionEnded={() => setState('expired')} />
      </AuthScreen>
    )
  }
  return (
    <AuthScreen label={t('auth.newPassword.label')} title={t('auth.newPassword.title')} onSubmit={submit} formRef={formRef} describedBy="newpw-problems">
      <NewPassword label={t('auth.field.newPassword')} value={password} invalid={invalid}
        hintId="newpw-hint" onChange={e => { setPassword(e.target.value); setInvalid(false); setProblems([]) }} />
      <Problems key={tries} id="newpw-problems" items={problems} />
      <Cluster>
        <Button variant="main" type="submit" vanish={false} disabled={busy} aria-busy={busy ? 'true' : undefined}>
          {busy ? t('auth.newPassword.busy') : t('auth.newPassword.submit')}
        </Button>
      </Cluster>
    </AuthScreen>
  )
}
