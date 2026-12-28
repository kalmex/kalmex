// What Kalmex may do on its own in the open business, a kit window opened from Businesses
// or another door: the one switch that pauses everything, one mode per kind of action (off, ask
// first, automatic) as a Choice in a form row, the suggestions from Kalmex's track record (only the owner's click
// changes a mode; Kalmex never changes it itself). Every member reads it; only owners and admins change modes
// or the pause. The backend and the database both check their role. Moving money is never possible.
// It stays current by itself: Pause or a mode changed by anyone, on any device, reads the settings
// again (useLive, `settings.permissions`).
// Built on the kit's parts and rules (packages/kalmex-ui/README.md): SectionHead for each section with its state
// once and one action, FormRow + Choice for a choice of values (never a row of toggles), KeyValue for what a member
// may only read, Window with Back, X and a short title.
import { refusalOf } from '../backend/refusal.js'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Window, Data, Text, Chip, Button, Note, Section, Stack, SectionHead, FormRow, Choice, KeyValue, DoneLight } from '@kalmex/ui/react'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { Problems } from '../ui/pieces.jsx'
import { canManage } from '../../components/account/roles.js'
import { createAgentClient, MODE_ORDER } from './agentClient.js'
import { useLive } from '../../live/useLive.js'

function KindRow({ kind, mode, canChange, busy, onPick }) {
  const { t } = useTranslation()
  const name = t(`ws.agent.kind.${kind.kind}`)
  const options = MODE_ORDER.filter((m) => kind.modes.includes(m)).map((m) => ({ value: m, label: t(`ws.agent.mode.${m}`) }))
  if (!canChange || kind.modes.length < 2) {
    return (
      <div data-kind={kind.kind} data-mode-now={mode}>
        <KeyValue label={name}>{t(`ws.agent.mode.${mode}`)}</KeyValue>
      </div>
    )
  }
  return (
    <div data-kind={kind.kind} data-mode-now={mode}>
      <FormRow label={name}>
        <Choice label={t('ws.agent.modeFor', { kind: name })} value={mode} options={options} disabled={!!busy}
          onChange={(m) => onPick(kind.kind, m)} data-testid={`mode-${kind.kind}`} />
      </FormRow>
    </div>
  )
}

export function AgentWindow({ onClose, onBack }) {
  const { t } = useTranslation()
  const { workspace, backend } = useWorkspace()
  const client = useMemo(() => createAgentClient({ backend }), [backend])
  const [view, setView] = useState(null)
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState('')
  const [done, setDone] = useState('')               // what really happened last, shown by the done light
  const canChange = canManage(workspace?.role)

  const load = useCallback(async () => {
    try {
      setView(await client.settings())
    } catch (e) { setProblems([refusalOf(t, e, 'refusal.fallback.agentLoad')]) }
  }, [client])
  useEffect(() => { load() }, [load])
  useLive(['settings.permissions'], load)

  async function act(key, fn, done) {
    setBusy(key); setProblems([]); setDone('')
    try { const v = await fn(); if (v && v.modes) setView((old) => ({ ...(old || {}), ...v })); if (done) done(v) }
    catch (e) { setProblems([refusalOf(t, e, 'refusal.fallback.agentChange')]) } finally { setBusy('') }
  }
  const pick = (kind, mode) => act(`mode:${kind}`, () => client.setMode(kind, mode),
    () => setDone(t('ws.agent.saved', { kind: t(`ws.agent.kind.${kind}`), mode: t(`ws.agent.mode.${mode}`) })))
  // Pause all and Resume all are one database change (both switches, and on Resume the work held for the pause goes
  // on: kalmex_business_pause): what is saved is what the window shows, nothing is half done
  const toggle = () => act('pause', () => (view.paused ? client.resume() : client.pause()),
    (v) => setDone(v && v.paused ? t('ws.agent.pausedNow') : t('ws.agent.resumedNow')))

  if (!workspace) return null
  return (
    <div data-testid="agent-window">
      <Window id="agent-settings" title={t('ws.agent.titleShort')} short={t('ws.agent.phone')} onBack={onBack}
        onClose={onClose}>
        <Stack>
          <Problems items={problems} />
          {done ? <DoneLight>{done}</DoneLight> : null}
          {!canChange ? <Note>{t('ws.agent.readOnly')}</Note> : null}
          {view === null && !problems.length ? <Note>{t('ws.agent.loading')}</Note> : null}
          {view ? (
            <>
              <Section>
                <div role="region" aria-label={t('ws.agent.pauseTitle')} data-paused={view.paused ? 'true' : 'false'}>
                  <SectionHead title={<Data of="business">{workspace.name}</Data>} note={canChange || view.paused ? t('ws.agent.pauseAbout') : null}
                    state={view.paused ? <Chip state="paused">{t('ws.agent.paused')}</Chip> : null}
                    action={canChange ? <Button variant="main" disabled={!!busy} data-testid="agent-pause"
                      aria-busy={busy === 'pause' ? 'true' : undefined} onClick={toggle}>
                      {view.paused ? t('ws.agent.resume') : t('ws.agent.pause')}</Button> : null} />
                  {view.paused && view.paused_by ? <Note>{t('ws.agent.pausedBy', { name: view.paused_by })}</Note> : null}
                </div>
              </Section>
              <Section>
                <div role="region" aria-label={t('ws.agent.kinds')}>
                  <Stack>
                    {!view.kinds?.length && <Note>{t('ws.agent.noKinds')}</Note>}
                    {(view.kinds || []).map((k) => (
                      <KindRow key={k.kind} kind={k} mode={(view.modes || {})[k.kind] || k.default} canChange={canChange}
                        busy={busy} onPick={pick} />
                    ))}
                  </Stack>
                </div>
              </Section>
              {(view.suggestions || []).length ? (
                <Section>
                  <div role="region" aria-label={t('ws.agent.suggestions')}>
                    <Stack>
                      <SectionHead title={t('ws.agent.suggestions')} />
                      {view.suggestions.map((s) => (
                        <div key={s.kind} data-suggestion={s.kind}>
                          <FormRow label={t(`ws.agent.kind.${s.kind}`)}
                            action={canChange ? <Button variant="ghost" disabled={!!busy} onClick={() => pick(s.kind, s.suggested_mode)}>
                              {t('ws.agent.acceptSuggestion')}</Button> : null}>
                            <Text>{t('ws.agent.suggestion', { count: s.approved, kind: t(`ws.agent.kind.${s.kind}`) })}</Text>
                          </FormRow>
                        </div>
                      ))}
                    </Stack>
                  </div>
                </Section>
              ) : null}
            </>
          ) : null}
        </Stack>
      </Window>
    </div>
  )
}
