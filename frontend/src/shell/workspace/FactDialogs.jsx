// The two questions about one saved fact, for every screen that offers them (What Kalmex knows, a row of the Action log):
// its new value, and whether to forget it. The server checks the change again; `onDone` gets the line to show.
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Dialog, Field, FormRow, Hint, Stack, Text, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { Problems } from '../ui/refusal.jsx'
import { refusal, refusalOf } from '../backend/refusal.js'
import { OUTCOME_WORDS } from '../../lib/chatOutcome.js'
import { factText } from '../../lib/factText.js'
import { useFormExit } from './business-profile/useFormExit.jsx'
import { correctionKey } from './factsClient.js'

export function CorrectDialog({ fact, client, onDone, onClose }) {
  const { t } = useTranslation()
  const [value, setValue] = useState(fact.value)
  const [busy, setBusy] = useState(false)
  const [problems, setProblems] = useState([])
  async function save(e) {
    e?.preventDefault()
    if (busy) return
    if (!value.trim()) { setProblems([refusal(t, 'form.value')]); return }
    setBusy(true); setProblems([])
    try { onDone(t(correctionKey(await client.correct(fact.id, { value })))) } catch (err) {
      setProblems([refusalOf(t, err, 'ws.facts.failed', { codes: { unavailable: OUTCOME_WORDS.unavailable, not_found: OUTCOME_WORDS.unavailable, role_required: 'ws.facts.notAllowed' } })]); setBusy(false)
    }
  }
  const exit = useFormExit(value !== fact.value, busy, save, onClose)
  return (
    <Dialog id="fact-correct" title={t('ws.facts.correctOf', { label: fact.label })} onClose={exit.close} data-testid="fact-correct">
      {exit.prompt}
      <form noValidate aria-label={t('ws.facts.correctOf', { label: fact.label })} onSubmit={save}>
        <FormRow label={t('ws.facts.newValue', { label: fact.label })}>
          <Field label={t('ws.facts.newValue', { label: fact.label })} name={`fact-${fact.id}`} value={value} disabled={busy} aria-invalid={!!problems.length}
            onChange={(e) => setValue(e.target.value)} />
        </FormRow>
        <Problems items={problems} />
        <WindowFoot plain away={<QuietButton onClick={exit.close}>{t('ws.facts.cancel')}</QuietButton>}>
          <Button type="submit" variant="main" vanish={false} disabled={busy} aria-busy={busy ? 'true' : undefined}>{t('ws.facts.save')}</Button>
        </WindowFoot>
      </form>
    </Dialog>
  )
}

export function ForgetDialog({ fact, client, onDone, onClose }) {
  const { t } = useTranslation()
  const [busy, setBusy] = useState(false)
  const [problems, setProblems] = useState([])
  const [copies, setCopies] = useState(null)
  useEffect(() => {
    let open = true
    client.copies(fact.id).then(counts => {
      if (!Number.isInteger(counts.sent) || !Number.isInteger(counts.saved)) throw new Error()
      if (open) setCopies(counts)
    }).catch(err => {
      if (open) setProblems([refusalOf(t, err, 'ws.facts.failed')])
    })
    return () => { open = false }
  }, [client, fact.id])
  async function forget() {
    if (!copies || busy) return
    setBusy(true); setProblems([])
    try { await client.forget(fact.id); onDone(t('ws.facts.forgotten')) } catch (err) {
      setProblems([refusalOf(t, err, 'ws.facts.failed', { codes: { unavailable: OUTCOME_WORDS.unavailable, not_found: OUTCOME_WORDS.unavailable, role_required: 'ws.facts.notAllowed' } })]); setBusy(false)
    }
  }
  return (
    <Dialog id="fact-forget" title={t('ws.facts.forget')} onClose={onClose} data-testid="fact-forget">
      <Stack role="alertdialog" aria-label={t('ws.facts.forget')}>
        <Problems items={problems} />
        {copies ? <Text>{t('ws.facts.forgetOne', { ...copies, fact: factText(fact) })}</Text>
          : !problems.length && <Hint>{t('ws.facts.loading')}</Hint>}
        <WindowFoot plain away={<QuietButton onClick={onClose}>{t('ws.facts.forgetNo')}</QuietButton>}>
          <Button variant="main" vanish={false} disabled={busy || !copies} aria-busy={busy ? 'true' : undefined} onClick={forget}>{t('ws.facts.forgetYes')}</Button>
        </WindowFoot>
      </Stack>
    </Dialog>
  )
}
