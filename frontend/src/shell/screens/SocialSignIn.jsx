// Google and Apple sign-in, as kit parts:
//   <SocialButtons>  "Continue with Google" / "Continue with Apple" on the log-in and sign-up screens, shown
//                    only for the providers the sign-in service has switched on (none until the keys exist)
//   <AuthCallback>   /auth/callback?code=...: where Google and Apple send the person back. The sign-in client
//                    trades the one-time code for a session with the verifier this browser kept when the
//                    sign-in started (PKCE); a code this browser did not start (a forged or forwarded link)
//                    is refused and signs no one in. Then the business gate opens the right business
//   <NotMe>          /not-me#alert=...: the "this was not me" link of a sign-in alert e-mail
import { refusal, refusalOf } from '../backend/refusal.js'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Button, Cluster, Hint, Panel, Text, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { useWorkspace } from '../workspace/WorkspaceProvider.jsx'
import { Loading, Problems } from '../ui/pieces.jsx'
import { AuthScreen } from '../ui/AuthScreen.jsx'
import { readAlertCode } from '../account/accountSecurity.js'
import { armEntrance } from '../../hud/entrance/entrance.js'

const NEXT_KEY = 'kalmex.social.next'

/** `children`: the page's own button that stands in the same column ("I already have an account"). */
export function SocialButtons({ next = '', children = null }) {
  const { t } = useTranslation()
  const { auth } = useAuth()
  const [shown, setShown] = useState({ google: false, apple: false })
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState('')
  useEffect(() => {
    let alive = true
    auth.providers().then((p) => { if (alive) setShown(p) })
    return () => { alive = false }
  }, [auth])
  const own = children ? <div data-orb-submit="">{children}</div> : null
  if (!shown.google && !shown.apple) return own
  async function go(provider) {
    setBusy(provider); setProblems([])
    try { sessionStorage.setItem(NEXT_KEY, next || '') } catch { /* blocked storage: the workspace opens */ }
    const r = await auth.signInWith(provider)
    if (!r.ok) { setBusy(''); setProblems([refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' })]) }
  }
  return (<>{own}
    <div role="group" aria-label={t('auth.social.group')}>
      <Hint>{t('auth.social.or')}</Hint>
      <div data-orb-submit="">
        {shown.google ? <Button variant="secondary" disabled={!!busy} onClick={() => go('google')}>{t('auth.social.google')}</Button> : null}
        {shown.apple ? <Button variant="secondary" disabled={!!busy} onClick={() => go('apple')}>{t('auth.social.apple')}</Button> : null}
      </div>
      <Problems items={problems} />
    </div>
  </>)
}

export function AuthCallback() {
  const { t } = useTranslation()
  const { status } = useAuth()
  const navigate = useNavigate()
  // Supabase reports a PKCE sign-in's problem in the query, an older one in the fragment
  const [link] = useState(() => {
    const q = new URLSearchParams(String(globalThis.location?.search || ''))
    const h = new URLSearchParams(String(globalThis.location?.hash || '').replace(/^#/, ''))
    return { problem: q.get('error_description') || q.get('error') || h.get('error_description') || h.get('error') || '',
      code: q.has('code') }
  })
  const problem = link.problem
  const [waited, setWaited] = useState(false)
  useEffect(() => { const id = setTimeout(() => setWaited(true), 15000); return () => clearTimeout(id) }, [])
  // the code or the problem leaves the address bar once the sign-in client is done with it
  useEffect(() => {
    if (status === 'loading') return
    try { if (location.search || location.hash) history.replaceState(history.state, '', location.pathname) } catch { /* not fatal */ }
  }, [status])
  useEffect(() => {
    if (status !== 'in') return
    let next = ''
    try { next = sessionStorage.getItem(NEXT_KEY) || ''; sessionStorage.removeItem(NEXT_KEY) } catch { next = '' }
    armEntrance()      // back from Google or Apple: a log-in, so the main view plays its entrance once
    navigate(next && next.startsWith('/') && !next.startsWith('//') ? next : '/', { replace: true })
  }, [status, navigate])
  // signed out after the client looked at the address: the code was refused (not this browser's sign-in,
  // used, expired) or nothing came back
  if (problem || status === 'out' || (waited && status !== 'in')) {
    // the provider's own words in the address are never shown: they are outside text
    const why = problem ? refusal(t, 'auth.social.failed')
      : link.code ? refusal(t, 'auth.social.notThisBrowser') : refusal(t, 'auth.social.noSession')
    return (
      <AuthScreen label={t('auth.social.label')} title={t('auth.social.failedTitle')}>
        <Problems items={[why]} />
        <Cluster><Button variant="main" vanish={false} onClick={() => navigate('/login', { replace: true })}>{t('auth.social.back')}</Button></Cluster>
      </AuthScreen>
    )
  }
  return <Loading />
}

export function NotMe() {
  const { t } = useTranslation()
  const { auth, status } = useAuth()
  const { backend } = useWorkspace()
  const navigate = useNavigate()
  const read = useRef(false)
  const [code, setCode] = useState(null)
  const [state, setState] = useState('ask')          // ask | busy | done | failed
  const [address, setAddress] = useState('unchanged')  // unchanged | restored | taken
  const [problem, setProblem] = useState('')
  useEffect(() => {
    if (read.current) return
    read.current = true
    const found = readAlertCode(globalThis.location?.hash)
    setCode(found)
    // the code leaves the address bar at once (no history, no Referer)
    try { history.replaceState(history.state, '', location.pathname) } catch { /* not fatal */ }
  }, [])
  async function endAll() {
    setState('busy')
    try {
      const r = await backend.request('/account/not-me', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code }), workspace: false })
      if (!r.ok) {
        const body = await r.json().catch(() => null)
        setProblem(refusalOf(t, body, 'sec.notMe.failed')); setState('failed'); return
      }
      const done = await r.json().catch(() => ({}))
      if (status === 'in') await auth.signOut()
      setAddress(done.address || 'unchanged')
      setState('done')
    } catch (e) { setProblem(refusalOf(t, e, 'sec.notMe.failed')); setState('failed') }
  }
  return (
    <AuthScreen single label={t('sec.notMe.label')} title={state === 'done' ? t('sec.notMe.doneTitle') : t('sec.notMe.title')}>
      {state === 'done' ? (
        <>
          <Text>{t(address === 'taken' ? 'sec.notMe.taken' : 'sec.notMe.done')}</Text>
          {address === 'restored' ? <Text>{t('sec.notMe.restored')}</Text> : null}
          {address === 'taken' ? null
            : <Cluster><Button variant="main" vanish={false} onClick={() => navigate('/reset')}>{t('sec.notMe.newPassword')}</Button></Cluster>}
        </>
      ) : !code ? (
        <>
          <Problems items={[refusal(t, 'sec.notMe.noCode')]} />
          <Cluster><Button variant="ghost" onClick={() => navigate('/login')}>{t('auth.social.back')}</Button></Cluster>
        </>
      ) : (
        <>
          <Text>{t('sec.notMe.lead')}</Text>
          {state === 'failed' ? <Problems items={[problem]} /> : null}
          <WindowFoot plain away={<QuietButton onClick={() => navigate('/login')}>{t('auth.social.back')}</QuietButton>}>
            <Button variant="main" vanish={false} disabled={state === 'busy'} aria-busy={state === 'busy' ? 'true' : undefined}
              onClick={endAll}>{t('sec.notMe.submit')}</Button>
          </WindowFoot>
          <Hint>{t('sec.notMe.hint')}</Hint>
        </>
      )}
    </AuthScreen>
  )
}
