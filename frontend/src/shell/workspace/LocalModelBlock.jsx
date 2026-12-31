// The model on this computer, as the AI models window's "On this computer" row and the first setup's entry show it.
// Always the signed-in person's OWN model (a
// computer serves only the person who set it up; nobody else in the business reaches its address, tests it or runs on it).
// One hook, `useLocalModel`, holds what is known (the saved setup, what Detect found, the check's progress) and does the
// work; the row reads its state from it (`localRow`), and `LocalModelBody` draws what the open row shows:
//   - the models found on this computer (by default only those under Apache 2.0 or MIT; the others fold under "Other
//     models on this computer"), each a whole row: a press takes it;
//   - the person's one choice, "Use it as": Guide only (the default: it explains Kalmex and writes, it does not act) or
//     Everything (advice, never a lock; below the bar Kalmex measured one plain warning, pressed once);
//   - under "More", closed: Test (one short fixed request, its reply, the time to the first word and the speed), Check this model (30 cases, advice, in the background), another address, the server's key,
//     the cloud model when this one does not answer, remove.
// The backend checks everything again (self-hosted only, local and private addresses only, cloud models refused, one usage
// ledger row at 0 per call). `look` (the window and the first setup): the hook looks for the model server by itself when
// it is shown and again every few seconds while nothing answers. The first setup has a page of its own from the same parts (selfHost/LocalSetup.jsx).
import { refusal, refusalOf } from '../backend/refusal.js'
import { Refusal, RefusalText } from '../ui/pieces.jsx'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DoneLight, Data, Dot, Button, Cluster, Field, FormRow, Hint, KeyValue, Label, Menu, MenuItem, Note, QuietButton, SwitchRow, Text, WindowFoot, Segments, Segment } from '@kalmex/ui/react'
import { testRefusal, checkLines, caseLine } from './modelsClient.js'
import { announceAiChange } from './aiState.js'
import { CheckProgress } from './CheckProgress.jsx'
import { markSeen } from './checkLine.js'

const CHECK_POLL_MS = 1500
const LOOK_AGAIN_MS = 4000

/** The state line after Detect, in plain words (a refused address is a refusal: detectRefusal). */
export function stateText(t, found) {
  if (!found) return ''
  if (found.state === 'found') {
    if (!found.count) return t('ws.ai.local.noModels')           // an answering server with no model: the one command to get one
    return found.runtime ? t('ws.ai.local.foundRuntime', { runtime: found.runtime, count: found.count })
      : t('ws.ai.local.found', { count: found.count })
  }
  if (found.state === 'nothing') return t('ws.ai.local.nothing')
  if (found.state === 'key') return t(found.code === 'key_wrong' ? 'ws.ai.local.keyWrong' : 'ws.ai.local.keyWanted')
  if (found.state === 'failed') return t('refusal.fallback.localDetect')
  return ''
}

/** Looked, and there is no model to choose from: looking again and another address stay in reach. */
export const noModels = (found) => !!found && !found.count
const WANTS_KEY = 'key_wanted'

/** Detect refused the address: the line of its code, else the address line. */
export function detectRefusal(t, found) {
  return found && found.state === 'refused' ? refusalOf(t, found, 'ws.ai.local.refused.address') : null
}

function licenseText(t, m) {
  if (!m.license_checked) return t('ws.ai.local.licenseNotChecked')
  return m.offered ? m.license : t('ws.ai.local.licenseOwnTerms', { license: m.license })
}

/** The models as whole rows: a press on a row takes that model. A row says something only when there is something to say:
 *  it is in use, it is being tested, its license is not one Kalmex offers by default, its name is too long. */
export function ModelRows({ models, chosen, busy, label, onUse }) {
  const { t } = useTranslation()
  return (
    <Menu label={label}>
      {models.map((m) => {
        const mine = chosen === m.id
        const testing = mine && busy === 'test'
        const tooLong = m.usable === false
        const note = testing ? t('ws.ai.local.testing') : mine ? t('ws.ai.local.inUse')
          : tooLong ? <span data-local-too-long="">{t('ws.ai.local.nameTooLong')}</span>
          : m.license_checked && m.offered ? null : licenseText(t, m)
        return (
          <MenuItem key={m.id} data-wrap-name="" title={m.name} data-local-model={m.name} data-local-in-use={mine ? '' : undefined} pressed={mine}
            icon={testing ? <Dot tone="cyan" pulse /> : null} note={note} disabled={mine || tooLong ? undefined : !!busy}
            aria-label={mine || tooLong ? undefined : t('ws.ai.local.useNamed', { model: m.name })}
            onClick={mine || tooLong ? undefined : () => onUse(m)}>
            <Data of="business" data-local-name="">{m.name}</Data>
          </MenuItem>
        )
      })}
    </Menu>
  )
}

/** What the window and the setup know about the model on this computer, and what they can do with it. */
export function useLocalModel(client, { onSaved, look = false } = {}) {
  const { t } = useTranslation()
  const [state, setState] = useState(null)
  const [address, setAddressAlone] = useState('')
  const [found, setFound] = useState(null)
  const [busy, setBusy] = useState('')
  const [problem, setProblem] = useState(null)
  const [done, setDone] = useState('')                // what really happened last (shown by the done light)
  const [keyDraft, setKeyDraft] = useState('')         // the typed key, kept here so the window can ask before it is lost
  const [result, setResult] = useState(null)
  const [failed, setFailed] = useState(null)        // a test that failed: its code and the refusal line chosen for it
  // a key is for one server: what was typed goes with the address it was typed for
  const setAddress = (next) => { setAddressAlone(next); setKeyDraft('') }
  const atSaved = !!state?.saved && address.trim().replace(/\/+$/, '') === state.address

  useEffect(() => {
    let live = true
    client.local().then((s) => {
      if (!live) return
      setState(s); setAddressAlone(s.address || s.default_address || '')
    }).catch((e) => { if (live) setProblem(refusalOf(t, e, 'refusal.fallback.localLoad')) })
    return () => { live = false }
  }, [client, t])

  // while the check runs, its progress is read again (n of 30); nothing else polls
  const running = state?.check?.state === 'running'
  useEffect(() => {
    if (!running) return undefined
    const timer = setInterval(() => { client.local().then(setState).catch(() => {}) }, CHECK_POLL_MS)
    return () => clearInterval(timer)
  }, [running, client])

  async function detect(e, quiet = false) {
    if (e && e.preventDefault) e.preventDefault()
    if (!address.trim()) return
    if (!quiet) { setBusy('detect'); setProblem(null); setDone(''); setResult(null); setFailed(null) }
    try {
      const r = await client.localDetect(address.trim(), keyDraft.trim())
      setFound(r)
      // at the default address with nothing there, Docker's address for the host is tried second: show where it was found
      if (r && ['found', 'key'].includes(r.state) && r.address && r.address !== address.trim()) setAddress(r.address)
    } catch (err) {
      if (!quiet) setProblem(refusalOf(t, err, 'refusal.fallback.localDetect'))
      else setFound((known) => known || { state: 'failed' })
    } finally { if (!quiet) setBusy('') }
  }
  // it looks by itself: once the saved state is read, then again while nothing answers (Detect stays)
  const lookNow = useRef(detect)
  lookNow.current = detect
  const selfHosted = !state || state.self_hosted !== false
  useEffect(() => {
    if (!look || !state || !selfHosted || !address.trim() || busy) return undefined
    const wait = !found ? 0 : ['nothing', 'failed'].includes(found.state) || (found.state === 'found' && !found.count) ? LOOK_AGAIN_MS : -1
    if (wait < 0) return undefined
    const timer = setTimeout(() => lookNow.current(null, true), wait)
    return () => clearTimeout(timer)
  }, [look, state, selfHosted, found, busy, address])

  async function use(m) {
    setBusy('save'); setProblem(null); setDone(''); setResult(null); setFailed(null)       // the last test was of another model
    try {
      const s = await client.localSave(address.trim(), m.id, keyDraft.trim())
      setState(s); setKeyDraft('')
      if (!s.capabilities) {
        setBusy('test')
        try {
          const r = await client.localTest()
          if (!r.ok) throw { status: r.status, ...r.error }
          await reread()
        } catch (err) { setFailed({ code: err?.code || '', refused: testRefusal(t, err) }) }
      }
      announceAiChange()
      if (onSaved) onSaved()
    } catch (err) {
      setProblem(refusalOf(t, err, 'refusal.fallback.localSave'))
    } finally { setBusy('') }
  }
  async function remove() {
    setBusy('remove'); setProblem(null); setDone(''); setResult(null); setFailed(null)
    try {
      setState(await client.localRemove()); setFound(null)
      setDone(t('ws.ai.local.removed'))
      announceAiChange()
      if (onSaved) onSaved()
    } catch (err) { setProblem(refusalOf(t, err, 'refusal.fallback.localRemove')) } finally { setBusy('') }
  }
  async function saveKey(key) {
    if (!key.trim()) return false
    setBusy('key'); setProblem(null); setDone('')
    try {
      setState(await client.localKeySave(key)); setKeyDraft('')
      setDone(t('ws.ai.local.keySaved'))
      return true
    } catch (err) { setProblem(refusalOf(t, err, 'ws.ai.local.keyNotStored')); return false } finally { setBusy('') }
  }
  async function removeKey() {
    setBusy('key'); setProblem(null); setDone('')
    try { setState(await client.localKeyRemove()); setDone(t('ws.ai.local.keyRemoved')) }
    catch (err) { setProblem(refusalOf(t, err, 'refusal.fallback.localKeyRemove')) } finally { setBusy('') }
  }
  async function startCheck() {
    setBusy('check'); setProblem(null); setDone('')
    try { setState(await client.localCheckStart()); announceAiChange() }
    catch (err) { setProblem(refusalOf(t, err, 'ws.ai.local.refused.local_failed')) } finally { setBusy('') }
  }
  async function stopCheck() {
    setBusy('check'); setProblem(null); setDone('')
    try { setState(await client.localCheckStop()); announceAiChange() }
    catch (err) { setProblem(refusalOf(t, err, 'refusal.fallback.localLoad')) } finally { setBusy('') }
  }
  async function setSwitch(values) {
    setBusy('switch'); setProblem(null); setDone('')
    try {
      const s = await client.localSwitch(values)
      setState(s)
      if (values.chat_on !== undefined) setDone(t(values.chat_on ? 'ws.ai.local.chatOnSaved' : 'ws.ai.local.chatOffSaved'))
      announceAiChange()
      if (onSaved) onSaved()
    } catch (err) { setProblem(refusalOf(t, err, 'refusal.fallback.localSave')) } finally { setBusy('') }
  }
  async function test() {
    if (!state || !state.model) return
    setBusy('test'); setProblem(null); setDone(''); setResult(null); setFailed(null)
    try {
      const r = await client.localTest()
      if (!r.ok) throw { status: r.status, ...r.error }
      setResult(r)
      await reread()
    }
    catch (err) { setFailed({ code: (err && err.code) || '', refused: testRefusal(t, err) }) } finally { setBusy('') }
  }
  const reread = () => client.local().then(setState).catch(() => {})
  // the key the server asked for. Of the server in use it is stored first; of another one it goes along with its address
  const giveKey = async () => {
    if (atSaved && !await saveKey(keyDraft)) return
    await (found?.state === 'key' ? detect() : test())
  }
  const wantsKey = found?.state === 'key' || (atSaved && failed?.code === WANTS_KEY)
  return { state, address, setAddress, atSaved, wantsKey, giveKey, found, busy, problem, done, keyDraft, setKeyDraft, result, failed, detect, use, remove, saveKey, removeKey,
    startCheck, stopCheck, setSwitch, test, reread }
}

/** The server answers, and only with its key: the one moment Kalmex asks for it. No form of its own: the first setup is one. */
export function KeyAsk({ L }) {
  const { t } = useTranslation()
  const off = !!L.busy || !L.keyDraft.trim()
  return (
    <div data-local-key-ask="">
      <FormRow label={t('ws.ai.local.key')} action={<Button variant="secondary" compact disabled={off} aria-busy={L.busy ? 'true' : undefined} onClick={L.giveKey}>{t('ws.ai.local.keyUse')}</Button>}>
        <Field label={t('ws.ai.local.key')} name="local-key" type="password" value={L.keyDraft} autoComplete="off" spellCheck={false} revealLabel={t('ws.ai.local.keyReveal')}
          onChange={(e) => L.setKeyDraft(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); if (!off) L.giveKey() } }} />
      </FormRow>
    </div>
  )
}

/** The open part of the row in the AI models window. The first setup has a page of its own (selfHost/LocalSetup.jsx). */
export function LocalModelBody({ L, openMore = false }) {
  const { t } = useTranslation()
  const { state, address, setAddress, found, busy, problem, result, failed } = L
  const [others, setOthers] = useState(false)
  const [more, setMore] = useState(openMore)
  const { keyDraft, setKeyDraft } = L
  const choice = useChatChoice(L)
  const [cases, setCases] = useState(false)
  if (!state) return <Refusal value={problem} />
  const chosen = state.model || ''
  const line = found ? stateText(t, found) : t('ws.ai.local.looking')
  const refusedAddress = detectRefusal(t, found)
  if (state.saved && state.allowed === false) {
    // The person's role no longer allows a local model; the row stays (it serves nothing) until removed
    return (
      <div role="region" aria-label={t('ws.ai.local.title')} data-local-block="" data-local-role="not-allowed">
        <div role="status" data-local-note="role"><Note><RefusalText value={refusal(t, 'ws.ai.local.roleNotAllowed')} /></Note></div>
        <Refusal value={problem} data-local-problem="" />
        <Cluster><Button variant="ghost" disabled={!!busy} aria-busy={busy === 'remove' ? 'true' : undefined} onClick={L.remove}>
          {t('ws.ai.local.remove')}</Button></Cluster>
      </div>
    )
  }
  const addressField = (
    <form noValidate aria-label={t('ws.ai.local.detect')} onSubmit={L.detect}>
      <FormRow label={t('ws.ai.local.address')}
        action={<Button variant="ghost" compact type="submit" disabled={!!busy || !address.trim()} aria-busy={busy === 'detect' ? 'true' : undefined}>
          {busy === 'detect' ? t('ws.ai.local.detecting') : t('ws.ai.local.detect')}</Button>}>
        <Field label={t('ws.ai.local.address')} name="local-address" value={address} inputMode="url" spellCheck={false}
          onChange={(e) => setAddress(e.target.value)} />
      </FormRow>
    </form>
  )
  const nothingYet = !found || !found.count
  const listed = found?.state === 'found' && [...(found.models || []), ...(others ? found.other || [] : [])].some((m) => m.id === chosen)
  return (
    <div role="region" aria-label={t('ws.ai.local.title')} data-local-block="">
      {!state.self_hosted ? <div role="status" data-local-note="not_self_hosted"><Note><RefusalText value={refusal(t, 'ws.ai.local.refused.not_self_hosted')} /></Note></div> : null}
      {nothingYet ? (
        <form noValidate aria-label={t('ws.ai.local.detect')} onSubmit={L.detect}>
          <Cluster>
            <Button variant="secondary" type="submit" disabled={!!busy || !address.trim()} aria-busy={busy === 'detect' ? 'true' : undefined}>
              {busy === 'detect' ? t('ws.ai.local.detecting') : t('ws.ai.local.detect')}</Button>
          </Cluster>
        </form>
      ) : null}
      {/^https:/i.test(address.trim()) ? <div role="note" data-local-note="https"><Hint>{t('ws.ai.local.httpsNote')}</Hint></div> : null}
      {line && nothingYet && state.self_hosted ? <div role="status" data-local-state={found?.state || 'looking'}><Note>{line}</Note></div> : null}
      {found?.state === 'key' ? <KeyAsk L={L} /> : null}
      <Refusal value={refusedAddress} data-local-state="refused" />
      <Refusal value={problem} data-local-problem="" />
      {L.done ? <DoneLight>{L.done}</DoneLight> : null}
      {found && found.state === 'found' ? (
        <>
          {!found.count ? null : found.models.length ? <ModelRows models={found.models} chosen={chosen} busy={busy} label={t('ws.ai.local.offered')} onUse={L.use} />
            : <Note>{t('ws.ai.local.noneOffered')}</Note>}
          {found.other.length ? (
            <>
              <Cluster><Button variant="ghost" aria-expanded={others} onClick={() => setOthers((v) => !v)}>
                {others ? t('ws.ai.local.hideOthers') : t('ws.ai.local.showOthers', { count: found.other.length })}</Button></Cluster>
              {others ? <ModelRows models={found.other} chosen={chosen} busy={busy} label={t('ws.ai.local.others')} onUse={L.use} /> : null}
            </>
          ) : null}
          {found.cloud_left_out ? <Hint>{t('ws.ai.local.cloudLeftOut', { count: found.cloud_left_out })}</Hint> : null}
        </>
      ) : null}
      {chosen ? (
        <>
          {listed ? null : <KeyValue label={t('ws.ai.local.inUseLabel')} data-local-in-use=""><Data title={state.name} of="business">{state.name}</Data></KeyValue>}
          <UseAs L={L} choice={choice} />
        </>
      ) : null}
      {failed ? <Refusal value={failed.refused} data-local-test="failed" data-code={failed.code} /> : null}
      {L.wantsKey && found?.state !== 'key' ? <KeyAsk L={L} /> : null}
      {/* taking the model away stood behind "More", and the owner had to ask where (27 Dec) */}
      <WindowFoot plain remove={chosen ? { label: t('ws.ai.local.remove'), text: t('ws.settings.key.remove'), ask: t('ws.ai.local.removeAsk'), yes: t('ws.settings.key.remove'),
        no: t('ws.settings.key.keep'), onConfirm: L.remove, disabled: !!busy } : undefined}>
        <QuietButton aria-expanded={more} onClick={() => setMore((v) => !v)} data-local-more="">{t('ws.ai.more')}</QuietButton>
      </WindowFoot>
      {more ? (
        <div data-local-more-body="">
          {chosen ? (
            <>
              <FormRow label={t('ws.ai.local.speed')} action={<Button variant="ghost" compact disabled={!!busy || !state.self_hosted} aria-busy={busy === 'test' ? 'true' : undefined}
                onClick={L.test} aria-label={t('ws.ai.local.test', { model: state.name })}>{busy === 'test' ? t('ws.ai.local.testing') : t('ws.ai.local.testShort')}</Button>}>
                {result && result.ok ? <span role="status" data-local-test="ok"><Text>{t(result.words_per_second ? 'ws.ai.local.timings' : 'ws.ai.local.firstWord',
                  { first: result.first_word_seconds, speed: result.words_per_second })}</Text></span> : null}
              </FormRow>
              <CheckPart L={L} cases={cases} onCases={() => setCases((v) => !v)} />
              <SwitchRow label={t('ws.ai.local.cloudFallback')} checked={!!state.cloud_fallback} disabled={!!busy} data-local-switch="fallback"
                onChange={(on) => L.setSwitch({ cloud_fallback: on })} />
            </>
          ) : null}
          {addressField}
          {/* of the server in use alone; another address asks for its own when it wants one */}
          {chosen && L.atSaved && !L.wantsKey ? (
            <>
              <form noValidate aria-label={t('ws.ai.local.key')} data-local-key={state.key_set ? 'set' : 'not-set'}
                onSubmit={async (e) => { e.preventDefault(); await L.saveKey(keyDraft) }}>
                <FormRow label={t('ws.ai.local.key')}
                  action={state.key_set && !keyDraft.trim()
                    ? <Button variant="ghost" compact disabled={!!busy} onClick={L.removeKey}>{t('ws.ai.local.keyRemove')}</Button>
                    : <Button variant="ghost" compact type="submit" disabled={!!busy || !keyDraft.trim()} aria-busy={busy === 'key' ? 'true' : undefined}>{t('ws.ai.local.keySave')}</Button>}>
                  <Field label={t('ws.ai.local.key')} name="local-key" type="password" value={keyDraft} autoComplete="off" spellCheck={false}
                    placeholder={state.key_set ? t('ws.ai.local.keySet') : undefined} revealLabel={t('ws.ai.local.keyReveal')}
                    onChange={(e) => setKeyDraft(e.target.value)} />
                </FormRow>
              </form>
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

/** What the model may do: Guide only (default) or Everything. No lock: below the bar Kalmex measured, or never checked,
 *  the first press of Everything shows one plain warning; pressed again it turns the model on, and after that no repeated
 *  warning (remembered for this model in this browser). */
export function useChatChoice(L) {
  const { state } = L
  const chatOn = !!state?.chat_on
  const warnKey = `kalmex.local.warned:${state?.model || ''}`
  const [warnedOf, setWarnedOf] = useState('')
  const warning = !!state?.model && warnedOf === state.model       // another model asks again
  const setWarning = (on) => setWarnedOf(on ? state?.model || '' : '')
  const below = !(state?.check && state.check.tested && state.check.tested.reached)
  const warned = (() => { try { return localStorage.getItem(warnKey) === '1' } catch { return false } })()
  const everything = () => {
    if (chatOn && !state?.others) return
    if (below && !warned && !warning) { setWarning(true); return }
    try { localStorage.setItem(warnKey, '1') } catch { /* private mode */ }
    setWarning(false); L.setSwitch({ chat_on: true })
  }
  const guide = () => { setWarning(false); if (chatOn) L.setSwitch({ chat_on: false }) }
  return { chatOn, warning, untold: chatOn && below && !warned, everything, guide, cancel: () => setWarning(false) }
}

/** The warning's two answers: the way out left, the gold one right. */
export function WarnFoot({ L, choice }) {
  const { t } = useTranslation()
  return (
    <WindowFoot plain away={<QuietButton onClick={choice.cancel}>{t('ws.ai.local.cancel')}</QuietButton>}>
      <Button variant="main" disabled={!!L.busy} onClick={choice.everything}>{t('ws.ai.local.warnConfirm')}</Button>
    </WindowFoot>
  )
}

/** "Use it as": two halves of one row. Words under it only when the model failed a part of its test. */
export function UseAs({ L, choice, foot = true }) {
  const { t } = useTranslation()
  const { state, busy } = L
  const { chatOn, warning, untold } = choice
  const off = !!busy || !state.self_hosted
  const kind = state.capabilities?.kind
  return (
    <div data-local-switch="chat">
      <Label>{t('ws.ai.local.useAs')}</Label>
      <Segments label={t('ws.ai.local.useAs')}>
        <Segment on={!chatOn && !warning} disabled={off} onClick={choice.guide}>{t('ws.ai.local.useAsGuide')}</Segment>
        <Segment on={chatOn || warning} disabled={off} onClick={choice.everything}>{t('ws.ai.local.useAsEverything')}</Segment>
      </Segments>
      {chatOn && state.others ? <div data-local-others=""><Note>{t('ws.ai.local.othersRemain')}</Note>
        <Button compact variant="ghost" disabled={off} onClick={choice.everything}>{t('ws.ai.local.othersToo')}</Button></div> : null}
      {untold ? <div data-local-note=""><Note>{t('ws.ai.local.warn')}</Note></div> : null}
      {!chatOn && !warning && kind && kind !== 'both' ? <Note>{t(`ws.ai.local.measured.${kind}`)}</Note> : null}
      {warning ? <div role="status" data-local-warning=""><Note>{t('ws.ai.local.warn')}</Note>{foot ? <WarnFoot L={L} choice={choice} /> : null}</div> : null}
    </div>
  )
}

/** The check of one saved model: advice, never a gate (the server runs it in the background and keeps the result). */
function CheckPart({ L, cases, onCases }) {
  const { t } = useTranslation()
  const { state, busy } = L
  const check = state.check || {}
  const stored = check.result
  const lines = checkLines(t, stored && stored.summary ? { ...stored.summary, passed: stored.passed } : null)
  const failedCases = (stored?.cases || []).filter((c) => !c.labelled)
  useEffect(() => { markSeen(check) }, [check.id, check.state])        // its result is on the screen: the notice has done its work
  return (
    <div data-local-check={check.state || 'idle'}>
      <FormRow label={t('ws.ai.local.check.title')} action={check.state === 'running'
        ? <Button variant="ghost" compact disabled={busy === 'check'} onClick={L.stopCheck}>{t('ws.ai.local.check.stop')}</Button>
        : <Button variant="ghost" compact disabled={!!busy || !state.self_hosted} aria-busy={busy === 'check' ? 'true' : undefined}
          onClick={L.startCheck}>{check.state === 'interrupted' || check.state === 'failed' ? t('ws.ai.local.check.again') : t('ws.ai.local.check.button')}</Button>} />
      {check.state === 'running' ? (
        <div role="status" data-local-check-progress="">
          <CheckProgress check={check} />
          <Hint data-local-check-close="">{t('ws.ai.local.check.closeLine')}</Hint>
        </div>
      ) : null}
      {check.state === 'failed' && check.reason ? <div role="status" data-local-check-failed=""><Note>{t(`ws.ai.local.check.runFailed.${check.reason}`)}</Note></div> : null}
      {check.state === 'interrupted' ? <div role="status" data-local-check-interrupted=""><Note>{t('ws.ai.local.check.interrupted')}</Note></div> : null}
      {check.state === 'stopped' ? <div role="status" data-local-check-stopped=""><Note>{t('ws.ai.local.check.stopped')}</Note></div> : null}
      {check.state !== 'running' && lines.length ? (
        <div role="status" data-local-check-result={stored.passed ? 'passed' : 'failed'}>
          {lines.map((l, i) => <Text key={i}>{l}</Text>)}
          {failedCases.length ? (
            <>
              <Cluster><Button variant="ghost" aria-expanded={cases} onClick={onCases}>
                {cases ? t('ws.ai.local.check.hideCases') : t('ws.ai.local.check.showCases', { count: failedCases.length })}</Button></Cluster>
              {cases ? <ul data-local-check-cases="">{failedCases.map((c) => <li key={c.id}><Hint>{caseLine(t, c)}</Hint></li>)}</ul> : null}
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
