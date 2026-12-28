// The facts of the open business (feature 3.2, S15 rebuilt on the agent runtime), a kit window opened from Businesses
// or another door: what the people of the business told Kalmex, each fact with where it came from (the
// exact words, who said it in which role, how and when). Correct a fact, forget it, restore it, erase it permanently,
// confirm a statement that waits for the owner. Business facts are every member's;
// my facts are mine; owners and admins also see the personal facts people shared with the business. The facts are
// kept and used only by the new brain: where it does not answer this business, the window says so. The backend and
// the database check every change again: this only decides which controls show.
// Built on the kit's parts and rules (packages/kalmex-ui/README.md): Window with Back, X and a short title, a Choice
// for the view, SectionHead, a Stack of facts, Dialog for a correction and for the forget question.
import { useLive } from '../../live/useLive.js'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DoneLight, Data, Window, WindowFoot, Text, Hint, Chip, Button, QuietButton, Cluster, Note, Stack, SectionHead, FormRow, Choice } from '@kalmex/ui/react'
import { FactReview } from './FactReview.jsx'
import { CorrectDialog, ForgetDialog } from './FactDialogs.jsx'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { Problems } from '../ui/pieces.jsx'
import { refusalOf } from '../backend/refusal.js'
import { OUTCOME_WORDS } from '../../lib/chatOutcome.js'
import { createFactsClient, viewsFor, chipOf, datesOf, originOf, reasonKey, groupByPerson, modeKey } from './factsClient.js'
import { formatDate, formatDateTime } from '../../lib/format.js'
import { factText, includesPhrase } from '../../lib/factText.js'
import { usePlaceState } from '../places/Places.jsx'

function Origin({ fact, line }) {
  const { t } = useTranslation()
  const o = originOf(fact)
  const d = datesOf(fact)
  return (
    <div data-origin="">
      {d ? <Hint>{t(d.key, { from: d.from ? formatDate(d.from) : '', until: d.until ? formatDate(d.until) : '' })}</Hint> : null}
      {o.quote && !includesPhrase(line, o.quote) ? <Note>{t('ws.facts.quote', { quote: o.quote })}</Note> : null}
      <Hint>{t('ws.facts.origin', { who: o.who || t('ws.facts.someone'), role: t(`ws.role.${o.role}`), how: t(o.howKey),
        when: formatDateTime(o.when) })}</Hint>
      {o.corrected ? <Hint>{t('ws.facts.corrects', { when: formatDateTime(o.corrected) })}</Hint> : null}
      {o.confirmedAt ? <Hint>{t('ws.facts.confirmedAt', { when: formatDateTime(o.confirmedAt) })}</Hint> : null}
    </div>
  )
}

function FactRow({ fact, busy, onConfirm, onCorrect, onForget, onReview }) {
  const { t } = useTranslation()
  const chip = chipOf(fact)
  const line = factText(fact)
  const why = reasonKey(fact.unconfirmed_reason)
  return (
    <li data-fact={fact.id} data-status={fact.status}>
      <Stack>
        <Cluster>
          <Text><Data of="business">{line}</Data></Text>
          <Chip state={chip.state}>{t(chip.key)}</Chip>
        </Cluster>
        {why ? <Note>{t(why)}</Note> : null}
        <Origin fact={fact} line={line} />
        {fact.status === 'forgotten' ? (
          <Button variant="ghost" onClick={() => onReview(fact)}>
            {t('ws.facts.forgottenAt', { when: formatDateTime(fact.forgotten_at) })}
          </Button>
        ) : fact.can_confirm || fact.can_change ? (
          <WindowFoot plain away={<>
            {fact.can_change ? <QuietButton icon="trash" disabled={!!busy} onClick={() => onForget(fact)}
              label={t('ws.facts.forgetOf', { label: fact.label })}>{t('ws.facts.forget')}</QuietButton> : null}
            {fact.can_erase && <QuietButton disabled={!!busy} onClick={() => onReview(fact, true)}>{t('ws.facts.erase')}</QuietButton>}
          </>}>
            {fact.can_confirm ? <Button variant="main" disabled={!!busy} onClick={() => onConfirm(fact)}
              aria-label={t('ws.facts.confirmOf', { label: fact.label })}>{t('ws.facts.confirm')}</Button>
              : fact.can_change && fact.status === 'active' ? <Button variant="ghost" disabled={!!busy} onClick={() => onCorrect(fact)}
                aria-label={t('ws.facts.correctOf', { label: fact.label })}>{t('ws.facts.correct')}</Button> : null}
          </WindowFoot>
        ) : null}
      </Stack>
    </li>
  )
}

/** The window's content for one business, given its facts client (the app's or a sample one). */
export function FactsView({ client, business, role, onBack, onClose }) {
  const { t } = useTranslation()
  const views = useMemo(() => viewsFor(role), [role])
  const [chosen, setView] = usePlaceState('view', 'business')
  const view = views.includes(chosen) ? chosen : 'business'
  const [data, setData] = useState(null)
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState('')
  const [receipt, setReceipt] = useState('')
  const [stamp, setStamp] = useState(0)
  const [dialog, setDialog] = useState(null)        // null | { correct: fact } | { forget: fact }

  const turn = useRef(0)
  const [reading, setReading] = useState(false)
  const load = useCallback(async (offset = 0) => {
    const mine = ++turn.current
    setProblems([]); setReading(true)
    try {
      const page = await client.list(view, offset)
      if (mine !== turn.current) return
      setData(old => offset && old ? { ...page, facts: [...old.facts, ...page.facts] } : page)
    } catch (e) {
      if (mine !== turn.current) return
      setProblems([refusalOf(t, e, 'ws.facts.failed', { codes: { unavailable: OUTCOME_WORDS.unavailable,
        not_found: OUTCOME_WORDS.unavailable, role_required: 'ws.facts.notAllowed' } })])
      if (!offset) setData(null)
    } finally {
      if (mine === turn.current) setReading(false)
    }
  }, [client, view, t])
  useEffect(() => {
    load()
    return () => { turn.current++ }
  }, [load, stamp])
  useLive(['actions.done', 'chats.chats'], () => { if (!dialog && !busy) setStamp(n => n + 1) })          // what was just said in the chat

  async function confirm(fact) {
    setReceipt(''); setBusy(`confirm:${fact.id}`); setProblems([])
    try { await client.confirm(fact.id); setReceipt(t('ws.facts.confirmDone')); setStamp((s) => s + 1) } catch (e) {
      setProblems([refusalOf(t, e, 'ws.facts.failed', { codes: { unavailable: OUTCOME_WORDS.unavailable, not_found: OUTCOME_WORDS.unavailable, role_required: 'ws.facts.notAllowed' } })])
    } finally { setBusy('') }
  }
  function done(said) { setDialog(null); setReceipt(said); setStamp((s) => s + 1) }
  const facts = (data && data.facts) || []
  const rows = (list) => (
    <Stack as="ul">
      {list.map((f) => <FactRow key={f.id} fact={f} busy={busy} onConfirm={confirm} onReview={(review, erase) => setDialog({ review, erase })}
        onCorrect={x => { setReceipt(''); setDialog({ correct: x }) }} onForget={x => { setReceipt(''); setDialog({ forget: x }) }} />)}
    </Stack>
  )
  return (
    <div data-testid="facts-window">
      <Window id="facts" title={t('ws.facts.title', { name: business })} short={t('ws.biz.facts')} onBack={onBack} onClose={onClose}>
        {receipt && <DoneLight>{receipt}</DoneLight>}
        <Note>{t('ws.facts.intro')}</Note>
        {data && modeKey(data.mode) ? <Hint>{t(modeKey(data.mode))}</Hint> : null}
        <FormRow label={t('ws.facts.views')}>
          <Choice label={t('ws.facts.views')} value={view} data-testid="facts-view"
            options={views.map((v) => ({ value: v, label: t(`ws.facts.view.${v}`) }))}
            onChange={(v) => { setView(v); setData(null) }} />
        </FormRow>
        <Problems items={problems} />
        <div role="region" aria-label={t(`ws.facts.view.${view}`)} data-view={view}>
          <SectionHead title={t(`ws.facts.view.${view}`)} note={data ? t('ws.facts.count', { count: data.total || facts.length }) : null} />
          {data === null && !problems.length ? <Note>{t('ws.facts.loading')}</Note> : null}
          {data === null && problems.length ? <Button variant="secondary" onClick={() => load()}>{t('auth.tryAgain')}</Button> : null}
          {data !== null && !facts.length ? <Note>{t(`ws.facts.empty.${view}`)}</Note> : null}
          {view === 'shared' ? groupByPerson(facts).map((g) => (
            <div key={g.name} role="group" aria-label={t('ws.facts.sharedBy', { name: g.name || t('ws.facts.someone') })}>
              <Hint>{t('ws.facts.sharedBy', { name: g.name || t('ws.facts.someone') })}</Hint>
              {rows(g.facts)}
            </div>
          )) : rows(facts)}
          {data?.next_offset != null ? <Button variant="secondary" disabled={reading || !!busy} aria-busy={reading}
            onClick={() => load(data.next_offset)}>{t('ws.actions.more')}</Button> : null}
        </div>
      </Window>
      {dialog && dialog.correct ? <CorrectDialog fact={dialog.correct} client={client} onDone={done} onClose={() => setDialog(null)} /> : null}
      {dialog?.review && <FactReview fact={dialog.review} erase={dialog.erase} client={client} onDone={done} onClose={() => setDialog(null)} />}
      {dialog && dialog.forget ? <ForgetDialog fact={dialog.forget} client={client} onDone={done} onClose={() => setDialog(null)} /> : null}
    </div>
  )
}

/** The Facts window of the open business, talking through the shell's backend client. */
export function FactsWindow({ onBack, onClose }) {
  const { workspace, backend } = useWorkspace()
  const client = useMemo(() => createFactsClient({ backend }), [backend])
  if (!workspace) return null
  return <FactsView client={client} business={workspace.name} role={workspace.role || 'member'} onBack={onBack} onClose={onClose} />
}
