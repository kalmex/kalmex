// Connect Google on an own server. Google lets only registered apps read mail, so whoever runs Kalmex registers theirs. The owner on
// 27 Dec, in front of five links without an answer to "Internal or External?": one link, then every press, step by step. Google's quick
// setup for personal use makes project, services and client on one page, without publishing and without a warning, and lets in only the
// account that made it. So every account brings its own (`another`), kept sealed with its own access (backend connectors/google.py).
// The backend says the return address (`setup.redirect`), so nobody has to work it out.
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, DocumentLink, Field, Guide, GuideCopy, GuideStep, Hint, QuietButton, Stack, WindowFoot } from '@kalmex/ui/react'
import { Problems } from '../ui/pieces.jsx'
import { refusal, refusalOf } from '../backend/refusal.js'

// Read on Google's own pages, 27 Dec 2026: support.google.com/cloud/answer/15544987 (the setup) and developers.google.com/workspace/
// guides/workspace-cli (`apis=ws` switches the Workspace services on). Through Google's account chooser first: the console opens with
// whichever account was used last. The client is a web application: a desktop one can not be given more permissions later.
export const GOOGLE = `https://accounts.google.com/AccountChooser?continue=${encodeURIComponent('https://console.cloud.google.com/auth/overview/personal?apis=ws')}`
const STEPS = ['open', 'type', 'address', 'agree', 'values', 'finish']
const APP_ID = /^[\w-]+\.apps\.googleusercontent\.com$/

/** another: an account is connected and one more is being added. The steps are the only way on: a second button here led the owner past
 *  them into Google's refusal. Whoever has an External app types its values again. */
export function GoogleSetup({ setup, another, onSave, onAway }) {
  const { t } = useTranslation()
  const [id, setId] = useState((!another && setup.id) || '')
  const [secret, setSecret] = useState('')
  const [copied, setCopied] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const kept = !another && setup.secret_set
  const ready = !!id.trim() && (!!secret.trim() || (kept && id.trim() === setup.id))
  async function copy() {
    try { await navigator.clipboard.writeText(setup.redirect); setCopied(true) } catch { /* the address stands there to be marked by hand */ }
  }
  async function submit(event) {
    event.preventDefault()
    if (busy || !ready) return
    if (!APP_ID.test(id.trim())) { setProblem(refusal(t, 'ws.conn.setup.wrongId')); return }
    setBusy(true); setProblem(null)
    try { await onSave({ id: id.trim(), secret: secret.trim() }) } catch (e) {
      setProblem(refusalOf(t, e, 'ws.conn.notice.failed', { source: 'connection' }))
    } finally { setBusy(false) }
  }
  const under = {
    open: <DocumentLink href={GOOGLE}>{t('ws.conn.setup.open')}</DocumentLink>,
    address: (
      <GuideCopy action={<Button type="button" variant="ghost" compact onClick={copy}>{copied ? t('ws.conn.setup.copied') : t('ws.conn.setup.copy')}</Button>}>
        <Hint data-wrap><Data of="business">{setup.redirect}</Data></Hint>
      </GuideCopy>
    ),
    values: <>
      <Field label={t('ws.conn.setup.id')} name="google-app-id" autoComplete="off" spellCheck={false} value={id} disabled={busy}
        placeholder={t('ws.conn.setup.id')} onChange={(e) => { setId(e.target.value); setProblem(null) }} />
      <Field label={t('ws.conn.setup.secret')} name="google-app-secret" type="password" autoComplete="off" spellCheck={false} value={secret} disabled={busy}
        revealLabel={t('selfHost.show')} placeholder={kept ? t('ws.conn.setup.kept') : t('ws.conn.setup.secret')}
        onChange={(e) => { setSecret(e.target.value); setProblem(null) }} />
    </>,
  }
  return (
    <form noValidate aria-label={t('ws.conn.setup.title')} onSubmit={submit} data-testid="google-setup" data-another={another ? '' : undefined}>
      <Stack>
        <Guide>
          {STEPS.map((step) => (
            <GuideStep key={step} data-setup-step={step} text={t(step === 'open' && another ? 'ws.conn.setup.step.openAnother' : `ws.conn.setup.step.${step}`)}>
              {under[step] || null}
            </GuideStep>
          ))}
        </Guide>
        {problem ? <Problems items={[problem]} /> : null}
        <WindowFoot away={<QuietButton disabled={busy} onClick={onAway}>{t('ws.conn.setup.away')}</QuietButton>}>
          <Button variant="main" type="submit" vanish={false} disabled={!ready || busy} aria-busy={busy ? 'true' : undefined}>
            {busy ? t('ws.conn.opening') : t('ws.conn.setup.title')}</Button>
        </WindowFoot>
      </Stack>
    </form>
  )
}
