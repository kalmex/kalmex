// The mails an answer wrote (its `mail.draft` notes): a quiet link to the reader beside the chat for each that has no card
// yet, and what the cards and the reader ask about them: every writing of a mail, its text as it stands now, its card.
import { useContext, useEffect } from 'react'
import { useKept } from '../chatKeep.js'
import { RequestContext } from '../RequestContext.js'
import { Data } from '@kalmex/ui/react'
import { Button } from '../../../lib/kit.js'
import { ClientScope, useClient } from '../ClientName.jsx'
import { filled } from '../clientText.js'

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
