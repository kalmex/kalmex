// S18.387: the line under an answer for every fact Kalmex kept or corrected in that turn ("Saved: Age 33, replaces 32") and its
// Undo. The words of the line and its state come from the stored note of the answer (the server's `fact.saved`) and from
// the fact store (GET .../facts: saved, undone or changed, and whether this person may change that fact); nothing is
// decided in the browser. A press asks the server, which answers what the store holds now (twice is the same answer).
import { useCallback, useEffect, useState } from 'react'
import { Button, Cluster, Data, Hint, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { factText } from '../../../lib/factText.js'

/** The facts the answer's saved note holds, as drawn: [{ id, what, old }]. */
export function savedFactsOf(notes) {
  const note = (notes || []).find(n => n && n.key === 'fact.saved')
  return (Array.isArray(note?.facts) ? note.facts : []).filter(f => f && typeof f.id === 'string').map(f => ({
    id: f.id,
    what: factText(f, ' '),
    old: f.old && f.old.value !== undefined && f.old.value !== null ? String(f.old.value) : '',
    waits: f.in_force === false,
  }))
}

function decisionLabel(t, notes, confirmation, accept) {
  const limit = notes?.find(n => n?.key === 'fact.limit')
  const units = {
    max_sentences: 'hud.chat2.facts.max_sentences',
    max_words: 'hud.chat2.facts.max_words',
    max_lines: 'hud.chat2.facts.max_lines',
  }
  if (confirmation.kind === 'style_confirm' && limit && Object.hasOwn(units, limit.unit) &&
    [limit.previous, limit.proposed].every(n => Number.isSafeInteger(n) && n > 0)) {
    return accept ? t(units[limit.unit], { count: limit.proposed }) : t('hud.chat2.facts.keepLimit', { limit: limit.previous })
  }
  return accept ? t('hud.chat2.facts.confirm') : t('hud.chat2.facts.keep')
}

export function SavedFacts({ confirmation, confirm, notes, backend, chat, rid, t }) {
  const facts = savedFactsOf(notes)
  const lines = (notes || []).find(n => n?.key === 'fact.already')?.lines || []
  const [states, setStates] = useState({})
  const [busy, setBusy] = useState(null)
  const [failed, setFailed] = useState(false)
  const base = chat && rid ? `/brain/v2/chats/${encodeURIComponent(chat)}/requests/${encodeURIComponent(rid)}/facts` : null
  const read = useCallback(async () => {
    if (!base || !backend) return
    try {
      const r = await backend.request(base)
      const got = r.ok ? await r.json().catch(() => null) : null
      if (Array.isArray(got?.facts)) setStates(old => ({ ...old, facts: Object.fromEntries(got.facts.map(f => [f.id, f])) }))
    } catch { /* the line stays as it was saved; the button waits for the store's word */ }
  }, [base, backend])
  const count = facts.length
  useEffect(() => { if (count) read() }, [count, read])
  const asking = confirm && confirmation
  if (!count && !lines.length && !asking) return null
  const undo = async (id) => {
    setBusy(id)
    setFailed(false)
    try {
      const r = await backend.request(`${base}/${encodeURIComponent(id)}/undo`, { method: 'POST' })
      const got = r.ok ? await r.json().catch(() => null) : null
      // a fact already gone is not found (404): the store's own state is read again, never assumed
      if (!got?.undone) setFailed(true)
    } catch { setFailed(true) }
    await read()
    setBusy(null)
  }
  const decide = accept => {
    const label = decisionLabel(t, notes, confirmation, accept), Press = accept ? Button : QuietButton
    return <Press {...(accept ? { compact: true, variant: 'main' } : {})} disabled={busy !== null}
      onClick={() => confirm(label, 0, { confirmation: { ...confirmation, accept } })}>{label}</Press>
  }
  return (
    <div data-testid="chat2-saved-facts">
      {facts.map(f => {
        const got = states.facts?.[f.id]
        const state = got?.state || 'saved'
        if (state === 'forgotten') return null
        const head = state === 'undone' ? 'hud.chat2.facts.undone' : state === 'changed' ? 'hud.chat2.facts.changed' : 'hud.chat2.facts.saved'
        return (
          <Cluster key={f.id} data-testid="chat2-saved-fact" data-state={state}>
            <Hint data-wrap data-testid="chat2-saved-line">
              {t(head)} <Data of="business">{f.what}</Data>
              {f.old && state === 'saved' ? <>{t('hud.chat2.facts.replaces')} <Data of="business">{f.old}</Data></> : null}
              {f.waits && state === 'saved' ? ` ${t('hud.chat2.facts.waits')}` : ''}
            </Hint>
            {state === 'saved' && got?.may_undo ? (
              <Button compact variant="secondary" data-testid="chat2-undo-fact" disabled={busy !== null} onClick={() => undo(f.id)}>
                {t('hud.chat2.facts.undo')}
              </Button>
            ) : null}
          </Cluster>
        )
      })}
      {asking ? (
        <WindowFoot plain away={decide(false)}>{decide(true)}</WindowFoot>
      ) : null}
      {lines.map(line => (
        <Cluster key={line} data-testid="chat2-already-fact">
          <Hint data-wrap data-testid="chat2-saved-line"><Data of="business">{line}</Data></Hint>
        </Cluster>
      ))}
      {failed ? <Hint data-testid="chat2-undo-failed">{t('hud.chat2.facts.undoFailed')}</Hint> : null}
    </div>
  )
}
