// The link in the confirmation email lands here. It confirms the address once, signs the person in and
// takes them into their workspace. Old or used links say so plainly and offer the way forward.
//
// Works with both kinds of links: ?token_hash=...&type=signup (the local stand-in and a custom email
// template) and the sign-in service's own redirect with the session or an error in the address hash.
import { refusal, refusalOf } from '../backend/refusal.js'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Button, Cluster, Text, Hint } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { armEntrance } from '../../hud/entrance/entrance.js'
import { Problems, Refusal } from '../ui/pieces.jsx'
import { AuthScreen } from '../ui/AuthScreen.jsx'
import { forgetPendingEmail } from './pendingEmail.js'

/** Read what the link carries. */
function readLink() {
  const q = new URLSearchParams(location.search)
  const h = new URLSearchParams(location.hash.replace(/^#/, ''))
  return {
    tokenHash: q.get('token_hash') || '',
    type: q.get('type') || 'signup',
    hashError: h.get('error_code') || h.get('error') || '',
    hashSession: h.has('access_token')
  }
}

/** Once a link is used up (or found too old), take it out of the address bar and the history. */
function forgetLink() {
  if (location.search || location.hash) history.replaceState(history.state, '', location.pathname)
}

export default function ConfirmEmail() {
  const { t } = useTranslation()
  const { auth, status } = useAuth()
  const navigate = useNavigate()
  const [link] = useState(readLink)
  const [state, setState] = useState(link.tokenHash || link.hashSession ? 'working' : link.hashError ? 'expired' : 'missing')
  const [problem, setProblem] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (link.hashError) forgetLink()
    if (!link.tokenHash) return undefined
    let alive = true
    auth.confirmEmail({ tokenHash: link.tokenHash, type: link.type }).then((r) => {
      if (!alive) return
      if (r.ok) { forgetLink(); setState('done'); return }
      if (r.error.code === 'link_expired') { forgetLink(); setState('expired'); return }
      // offline or the service is down: the link is still good, keep it for another try
      setState('failed')
      setProblem(refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' }))
    })
    return () => { alive = false }
  }, [auth, link, t, attempt])

  // signed in (by the link above, or by the service's own redirect): into the workspace
  useEffect(() => {
    if (status === 'in' && (state === 'done' || (state === 'working' && link.hashSession))) {
      forgetPendingEmail()
      // an e-mail sign-in link is a log-in: the main view plays its entrance once
      if (link.type === 'email') armEntrance()
      // the workspace says "confirmed" (or "signed in", for an e-mail sign-in link) once it is on screen
      // (the kit restarts for the signed-in person first)
      navigate('/', { replace: true, state: { notice: link.type === 'email' ? 'auth.login.linkDone' : 'auth.confirm.done' } })
    }
  }, [status, state, link.hashSession, link.type, navigate])

  if (state === 'expired' || state === 'missing') {
    const refused = state === 'expired' ? refusal(t, 'auth.confirm.expiredBody') : refusal(t, 'auth.confirm.missing')
    return (
      <AuthScreen label={t('auth.confirm.label')} title={state === 'expired' ? t('auth.confirm.expiredTitle') : t('auth.confirm.title')}>
        <Refusal value={refused} look="text">
          <Cluster><Button variant="main" vanish={false} onClick={() => navigate('/login', { replace: true })}>{t('auth.confirm.toLogin')}</Button></Cluster>
        </Refusal>
      </AuthScreen>
    )
  }
  return (
    <AuthScreen label={t('auth.confirm.label')} title={t('auth.confirm.title')}>
      {state === 'failed'
        ? <>
            <Problems items={[problem]} />
            <Cluster><Button variant="main" vanish={false} onClick={() => { setState('working'); setAttempt((n) => n + 1) }}>{t('auth.tryAgain')}</Button></Cluster>
          </>
        : <div role="status" aria-live="polite"><Hint>{t('auth.confirm.working')}</Hint></div>}
    </AuthScreen>
  )
}
