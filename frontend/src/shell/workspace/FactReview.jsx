import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, Dialog, Hint, QuietButton, Stack, Text, WindowFoot } from '@kalmex/ui/react'
import { formatDateTime } from '../../lib/format.js'
import { factText } from '../../lib/factText.js'
import { refusalOf } from '../backend/refusal.js'
import { Refusal } from '../ui/refusal.jsx'
import { createFactsClient } from './factsClient.js'

export function FactMark({ mark, backend, me, onDone }) {
  const { t, i18n } = useTranslation()
  const client = useMemo(() => createFactsClient({ backend }), [backend])
  const [open, setOpen] = useState(false)
  const [failed, setFailed] = useState(false)
  const when = formatDateTime(mark.at)
  if (mark.kind === 'erased') {
    return <span data-testid="fact-erased" dir={i18n.dir()}><Text>{t('ws.facts.erasedAt', { label: mark.label || t('ws.facts.generic'), when })}</Text></span>
  }
  async function review() {
    setFailed(false)
    try {
      const fact = await client.one(mark.fact_id)
      if (fact.status !== 'forgotten') { onDone(); return }
      setOpen(fact)
    } catch (error) { setFailed(refusalOf(t, error, 'ws.facts.failed')) }
  }
  return <>
    <Button compact variant="ghost" data-testid="fact-forgotten" onClick={review}>
      <span dir={i18n.dir()}>{t('ws.facts.forgottenAt', { when })}</span>
    </Button>
    {failed && <Refusal value={failed} />}
    {open && <FactReview fact={open} client={client} me={me} onClose={() => setOpen(false)}
      onDone={() => { setOpen(false); onDone() }} />}
  </>
}

export function FactReview({ fact, client, me, onClose, onDone, erase = false }) {
  const { t, i18n } = useTranslation()
  const [deleting, setDeleting] = useState(erase)
  const [other, setOther] = useState(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [plan, setPlan] = useState(null)
  useEffect(() => {
    if (!deleting) return
    let current = true
    client.preview(fact.id).then(result => {
      if (current) setPlan(result)
    }).catch(error => {
      if (current) setFailed(refusalOf(t, error, 'ws.facts.failed'))
    })
    return () => { current = false }
  }, [client, deleting, fact.id, t])
  const who = (me && fact.forgotten_by === me) || fact.forgotten_by_me ? t('ws.facts.you')
    : (fact.origin?.by?.id === fact.forgotten_by && fact.origin?.by?.name) || t('ws.facts.memberFallback')
  async function change() {
    if (busy) return
    setBusy(true)
    setFailed(false)
    try {
      if (deleting) {
        const result = await client.erase(fact.id, plan.mark)
        if (!result?.forgotten) throw new Error()
        onDone(t('ws.facts.erased'))
      } else {
        const result = await client.restore(fact.id, other?.id)
        if (result?.conflict) setOther(await client.one(result.conflict))
        else if (['active', 'unconfirmed'].includes(result?.status)) onDone(t('ws.facts.restored'))
        else throw new Error()
      }
    } catch (error) { setFailed(refusalOf(t, error, 'ws.facts.failed')) }
    finally { setBusy(false) }
  }
  return (
    <Dialog id="fact-review" title={t(deleting ? 'ws.facts.erase' : 'ws.facts.review')} onClose={onClose} data-testid="fact-review">
      <Stack dir={i18n.dir()}>
        {deleting ? <>
          <Text data-wrap>{t('ws.facts.eraseAsk')}</Text>
          {plan?.removing.map(row => <Text key={row.id} data-wrap>
            <Data of="business">{factText(row)}</Data>
          </Text>)}
          {plan?.staying.map(row => <Text key={row.id} data-wrap>
            {t('ws.facts.stays', { fact: factText(row) })}
          </Text>)}
        </> : <>
          <Text data-wrap><Data of="business">{factText(fact)}</Data></Text>
          <Hint>{t('ws.facts.savedAt', { when: formatDateTime(fact.origin?.said_at) })}</Hint>
          <Hint data-wrap>{t('ws.facts.forgottenBy', { when: formatDateTime(fact.forgotten_at), who })}</Hint>
          {other && <Text data-wrap>{t('ws.facts.replaceActive', { value: other.value })}</Text>}
        </>}
        {failed && <Refusal value={failed} />}
        <WindowFoot away={deleting || other ? <QuietButton disabled={busy} onClick={onClose}>{t(other ? 'ws.facts.keepCurrent' : 'ws.facts.cancel')}</QuietButton>
          : fact.can_erase && <QuietButton icon="trash" disabled={busy} data-testid="fact-erase" onClick={() => setDeleting(true)}>{t('ws.facts.erase')}</QuietButton>}>
          {(deleting ? fact.can_erase : fact.can_restore) && <Button variant="main" vanish={false} disabled={busy || (deleting && !plan?.mark)}
            data-testid="fact-apply" onClick={change}>
            {t(deleting ? 'ws.facts.erase' : other ? 'ws.facts.replace' : 'ws.facts.restore')}
          </Button>}
        </WindowFoot>
      </Stack>
    </Dialog>
  )
}
