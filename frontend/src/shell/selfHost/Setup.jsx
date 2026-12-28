// The key screen: an orb screen like the sign-in (S10.33 parts E and E2). First whose AI it is, a row each: a key of a company, or free on
// this computer (owner, 27 Dec: that stood in a list that said "Anthropic", with no way back). Then its page: the key field, the shared result line,
// and the foot every Kalmex window has: "Set up later" quiet at its start, one gold button at its end ("Save key" checks first). After the key is saved the main button becomes
// "Open Kalmex": the same hand-over as a log-in (hud/entrance/handover.js), into the main screen with the orb.
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Field, Pick, Picks, QuietButton, WindowFoot } from '@kalmex/ui/react'
import { useWorkspace } from '../workspace/WorkspaceProvider.jsx'
import { Loading, Labelled } from '../ui/pieces.jsx'
import { AuthScreen } from '../ui/AuthScreen.jsx'
import { ResultLine, ResultHint, stateOf } from '../ui/ResultLine.jsx'
import { beginHandOver } from '../../hud/entrance/handover.js'
import { LocalSetup } from './LocalSetup.jsx'
import { createModelsClient } from '../workspace/modelsClient.js'
import { CHOICES, KEY_PAGES, setupClient } from './setupClient.js'
import { announceAiChange } from '../workspace/aiState.js'
import { total } from '../workspace/usageCost.js'
import { config } from '../config.js'

export function KeyScreen({ onDone, models, client }) {
  const { t } = useTranslation()
  const [localSaved, setLocalSaved] = useState(false)     // a model on this computer was chosen in this screen
  const choices = CHOICES.filter((c) => c.kind !== 'local' || config.selfHost)     // a model on this computer only where it can work
  const [provider, setProvider] = useState(null)         // null: the first page
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [tested, setTested] = useState('ok')         // what the test call said of the saved key
  const [status, setStatus] = useState('')           // '', ok-less answers: rejected, unavailable, saved; busy while it runs
  const [folding, setFolding] = useState(false)
  const [how, setHow] = useState('open')
  const [cap, setCap] = useState(null)               // the month's limit this installation starts with
  const formRef = useRef(null)
  useEffect(() => {
    let active = true
    models.usage().then((u) => { if (active && Number(u?.cap_usd) > 0) setCap(total(u.cap_usd, u.cost_currency)) }).catch(() => {})
    return () => { active = false }
  }, [models])
  const local = CHOICES.find((c) => c.id === provider)?.kind === 'local'
  const saved = local ? localSaved : status === 'saved'
  const name = provider ? t(`selfHost.provider.${provider}`) : ''
  const go = (next) => { setProvider(next); setStatus(''); setKey('') }
  async function save(anyway = false) {
    if (busy || !key.trim()) return
    setBusy(true); setStatus('checking')
    try { const got = await client.saveChecked(provider, key, { anyway }); setTested(got.tested || 'ok'); setStatus(got.tested === 'rejected' ? 'rejected' : got.status); if (anyway) setKey('') } catch { setStatus('unavailable') }
    finally { setBusy(false) }
  }
  function open(kind) { setHow(kind); beginHandOver(); setFolding(true) }
  const back = saved && !local ? null : <QuietButton icon="back" disabled={busy || folding} data-testid="setup-back" onClick={() => go(null)}>{t('selfHost.back')}</QuietButton>
  const submit = (event) => { event.preventDefault(); if (!provider) return; if (saved) open('open'); else save(false) }
  const state = stateOf(status === 'saved' && tested !== 'ok' ? 'unavailable' : status)     // green only when the test call worked
  const words = status === 'checking' ? t('selfHost.checking') : status === 'saved' ? (tested === 'ok' ? t('selfHost.saved') : t(`ws.ai.keyState.${tested}`))
    : status === 'rejected' && tested === 'rejected' ? t('ws.ai.keyState.rejected')     // refused by the test call after the save
    : status ? t(`selfHost.${status}`, { provider: name }) : ''
  return <AuthScreen label={t('selfHost.label')} title={provider ? name : t('selfHost.title')}
    onSubmit={submit} formRef={formRef} describedBy="setup-result" busy={busy} error={status === 'rejected' || status === 'unavailable' ? status.length : 0}
    folding={folding} onFolded={() => { setKey(''); onDone(how) }}>

    {!provider ? <>
      <Picks label={t('selfHost.title')} data-testid="setup-provider">
        {choices.map((c) => <Pick key={c.id} disabled={folding} data-provider={c.id} note={t(c.kind === 'local' ? 'selfHost.note.local' : 'selfHost.note.cloud')}
          onClick={() => go(c.id)}>{t(`selfHost.provider.${c.id}`)}</Pick>)}
      </Picks>
      <WindowFoot plain away={<QuietButton disabled={folding} onClick={() => open('later')}>{t('selfHost.later')}</QuietButton>} />
    </> : local ? <LocalSetup client={models} away={back} saved={saved} folding={folding} onSaved={() => setLocalSaved(true)} /> : <>
    <Labelled label={t('selfHost.key')}>
      <Field label={t('selfHost.key')} name="api-key" type="password" autoComplete="off" autoFocus spellCheck={false} disabled={busy || saved || folding}
        revealLabel={t('selfHost.show')}
        value={key} onChange={(event) => { setKey(event.target.value); setStatus('') }} />
    </Labelled>
    <ResultHint>{t('selfHost.where', { provider: name, page: KEY_PAGES[provider] })}{cap ? ` ${t('selfHost.cap', { cap })}` : null}</ResultHint>
    <div id="setup-result">
      <ResultLine state={state} actions={status === 'unavailable'
        ? <Button variant="ghost" compact disabled={busy || !key.trim()} onClick={() => save(true)}>{t('selfHost.anyway')}</Button> : null}>{words}</ResultLine>
    </div>
    <WindowFoot plain away={back}>
      {saved
        ? <Button variant="main" type="submit" vanish={false} disabled={folding}>{t('selfHost.open')}</Button>
        : <Button variant="main" type="submit" vanish={false} disabled={busy || folding || !key.trim()} aria-busy={busy ? 'true' : undefined}>
          {busy ? t('selfHost.checking') : t('selfHost.save')}</Button>}
    </WindowFoot>
    </>}
  </AuthScreen>
}

const LATER = 'kalmex.setup.later'
const laterNow = (id) => { try { return localStorage.getItem(LATER) === id } catch { return false } }

/** The first setup (S10.33 E2): while an owner of a self-hosted Kalmex holds no key and has not said "later" in this
 *  session, the key screen stands before the main screen. A reload in the middle shows it again; "Open Kalmex" and "Set up
 *  later" end it the way a log-in ends, into the main screen. */
export default function Setup({ children }) {
  const { backend, settings, workspace } = useWorkspace()
  const client = useMemo(() => setupClient(backend, settings, { check: config.selfHost }), [backend, settings])
  const models = useMemo(() => createModelsClient({ backend }), [backend])
  const [needed, setNeeded] = useState(null)
  useEffect(() => {
    let active = true
    setNeeded(null)
    if (laterNow(workspace?.id)) { setNeeded(false); return undefined }
    client.needed(async () => !!(await models.local()).saved).then((value) => { if (active) setNeeded(value) }).catch(() => { if (active) setNeeded(true) })
    return () => { active = false }
  }, [client, models, workspace?.id])
  if (needed === null) return <Loading />
  if (!needed) return children
  return <KeyScreen client={client} models={models} onDone={(how) => {
    try { if (how === 'later') localStorage.setItem(LATER, workspace?.id || '') } catch { /* private mode */ }
    announceAiChange(); setNeeded(false)
  }} />
}
