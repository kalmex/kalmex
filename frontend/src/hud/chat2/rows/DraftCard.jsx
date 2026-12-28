// A draft for someone else in an answer (S18 - LINES-RULES-G1; checks/design-lines-and-rules/DESIGN.md 4.3 (e)): the
// answer's `draft` note is its typed record, written by code (backend/services/brain/commitments.py `note`): who it is
// for and where the draft stands in the answer's words, counted in UTF-16 units as the screen counts them. A quote
// offers copying. A stored mail uses the reader beside the chat. The words around it are drawn as Kalmex's words. Nothing here reads a word
// of the text to find the draft. The draft is a part of its exchange window: a line and
// the draft as a quote, no frame of its own.
import { useContext, useEffect } from 'react'
import { useKept } from '../chatKeep.js'
import { RequestContext } from '../RequestContext.js'
import { Data, useKalmex } from '@kalmex/ui/react'
import { Button, Cluster, ExchangePart } from '../../../lib/kit.js'
import { KalmexWords, TEXT_STYLE } from './KalmexWords.jsx'
import { ClientScope, useClient } from '../ClientName.jsx'
import { filled } from '../clientText.js'

/** The answer's draft notes that fit its text, in order, each as [from, to, who] (a note out of range is dropped,
 *  never guessed). */
export function draftsOf(answer) {
  const text = String(answer?.text || '')
  const notes = Array.isArray(answer?.notes) ? answer.notes : []
  const out = []
  let at = 0
  for (const n of notes) {
    const { start: from, end: to, for: who } = (n && typeof n === 'object' && n.draft) || {}
    if (!Number.isInteger(from) || !Number.isInteger(to) || from < at || to < from || to > text.length) continue
    out.push([from, to, typeof who === 'string' ? who : ''])
    at = to
  }
  return out
}

/** The answer's words cut at its drafts: [{ type: 'words' | 'draft', text, for }]. */
export function draftParts(answer) {
  const text = String(answer?.text || '')
  const parts = []
  let at = 0
  for (const [from, to, who] of draftsOf(answer)) {
    if (from > at && text.slice(at, from).trim()) parts.push({ type: 'words', text: text.slice(at, from).trim() })
    if (to > from && text.slice(from, to).trim()) parts.push({ type: 'draft', text: text.slice(from, to).trim(), for: who })
    at = to
  }
  if (text.slice(at).trim()) parts.push({ type: 'words', text: text.slice(at).trim() })
  return parts
}

// A text-only quote in an older answer has no stored mail and no decision.
function DraftCard({ text, to, t }) {
  const { toast } = useKalmex()
  const title = to ? t('hud.chat2.draftFor', { for: to }) : t('hud.chat2.draftTitle')
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); toast(t('hud.chat2.draftCopied')) } catch { toast(t('hud.chat2.copyFailed')) }
  }
  return (
    <ExchangePart kind="draft" data-testid="chat2-draft" aria-label={title}>
      <Data of="business" block data-testid="chat2-draft-title">{title}</Data>
      <blockquote className="k-exchange__quote">
        <Data of="model" block data-testid="chat2-draft-text" style={{ ...TEXT_STYLE, whiteSpace: 'pre-wrap' }}>{text}</Data>
      </blockquote>
      <Cluster><Button compact data-testid="chat2-draft-copy" onClick={copy}>{t('hud.chat2.draftCopy')}</Button></Cluster>
    </ExchangePart>
  )
}

// Stored drafts without a decision yet have a quiet reading link. Once a card
// owns the draft, its exchange and the wide reader are the only controls.
export function MailDrafts({ notes, rid, requests, t }) {
  const { read } = useContext(RequestContext)
  return (notes || []).filter(d => d?.key === 'mail.draft' && typeof d.text === 'string'
    && !cardOf(requests, d.draft_id)).map(d => (
    <div key={d.draft_id} data-testid="chat2-draft">
      <Button variant="link" onClick={() => read({ draft: d.draft_id, rid })}>
        <ClientScope id={writingOf(d.draft_id, rid)} draft={d.draft_id}><DraftName note={d} t={t} /></ClientScope>
      </Button>
    </div>
  ))
}

function DraftName({ note, t }) {
  const { client } = useClient()
  const to = (!client?.suggested && client?.email) || (!note.new_to && note.to)          // one that was given or chosen, never a suggested or a made up one
  return <Data of="business">{to ? t('hud.chat2.draftMail', { for: String(to) })
    : t('hud.chat2.requests.draft') + ': ' + filled(note.subject, client)}</Data>
}

/** Every writing of a mail in these requests, the oldest first: [{ req, note }]. */
export function notesOf(requests) {
  return [...requests].sort((a, b) => a.seq - b.seq).flatMap(req => (req.answer?.notes || []).filter(n => n?.key === 'mail.draft' && typeof n.text === 'string').map(note => ({ req, note })))
}

/** One writing of a mail: the same draft written anew in a later answer is another one. */
export function writingOf(draft, rid) { return draft + ':' + rid }

/** The mail as it stands on the server now, with what the person typed into it: { subject, text, to, from }, null until it is read; and the way to set it. */
export function useStored(draft, rid, cid, backend, wanted) {
  const [now, setNow] = useKept('draft:now:' + writingOf(draft, rid), null)
  useEffect(() => {
    if (!wanted || now || !backend) return undefined
    const controller = new AbortController()
    backend.request(`/brain/v2/chats/${encodeURIComponent(cid)}/drafts/${encodeURIComponent(draft)}`, { signal: controller.signal })
      .then(response => response.ok ? response.json() : null).then(got => { if (typeof got?.text === 'string' && !controller.signal.aborted) setNow(old => old || got) }).catch(() => {})
    return () => controller.abort()
  }, [wanted, now, backend, cid, draft, setNow])
  return [now, setNow]
}

/** The card that says how a stored mail stands, wherever in the chat it is: that it went out, else that it waits, else
 *  that it was saved. A refused or failed card says nothing about the mail. */
export function cardOf(requests, draft) {
  const cards = Object.values(requests || {}).sort((a, b) => a.seq - b.seq).flatMap(r => r.actions || []).filter(a => a.draft === draft)
  const last = test => cards.filter(test).at(-1)
  return last(card => card.tool === 'send_draft' && (card.state === 'done' || card.state === 'unsure')) || last(card => card.state === 'waiting')
    || last(card => card.tool === 'save_draft' && card.state === 'done')
}

/** An answer's words with its drafts drawn as draft cards; an answer with no draft note is its words alone. */
export function WordsWithDrafts({ answer, testid, t }) {
  const parts = draftParts(answer)
  if (parts.every(p => p.type === 'words')) return <KalmexWords text={answer.text} testid={testid} />
  return (
    <div data-testid={testid} data-drafts={parts.filter(p => p.type === 'draft').length}
      style={{ display: 'flex', flexDirection: 'column', gap: 'var(--k-gap-row)' }}>
      {parts.map((p, i) => p.type === 'draft'
        ? <DraftCard key={i} text={p.text} to={p.for} t={t} />
        : <KalmexWords key={i} text={p.text} />)}
    </div>
  )
}
