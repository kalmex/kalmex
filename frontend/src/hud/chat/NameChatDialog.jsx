// "Name this chat" (the chat menu): a kit Dialog with the chat's name, saved through the chats client
// (hud/chat2/chatsClient.js)
// (PATCH /chats/{cid}/title, S13's rename: the person's own chat only; the name is kept and the lists show it).
// S14 round 8: it was a stub that answered "not connected"; a missing feature is never an outage.
import { refusal, refusalOf } from '../../shell/backend/refusal.js'
import { Refusal } from '../../shell/ui/refusal.jsx'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useFormExit } from '../../shell/workspace/business-profile/useFormExit.jsx'
import { Dialog, Field, FormRow, Button, Note, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { formatDateTime } from '../../lib/format.js'

export function NameChatDialog({ chats, cid, startedAt = null, current = '', onDone, onClose }) {
  const { t } = useTranslation()
  const [title, setTitle] = useState(() => formatDateTime(startedAt) || (current === 'New chat' ? '' : current))
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const first = useRef(title)
  // Save, from the button or from the close question: the dialog closes itself on success, so it answers false then
  async function save(e) {
    e?.preventDefault?.()
    if (busy) return false
    if (!title.trim()) { setProblem(refusal(t, 'hud.chatName.empty')); return false }
    setBusy(true); setProblem('')
    const r = await chats.name(cid, title)
    setBusy(false)
    if (r.ok) { exit.allowReload(); onDone && onDone(r.title); onClose(); return false }
    setProblem(refusalOf(t, { code: r.error }, 'hud.chatName.failed', { codes: { not_yours: 'hud.chatName.notYours' } }))
    return false
  }
  const exit = useFormExit(title !== first.current, busy, save, onClose)
  return (
    <Dialog id="name-chat" title={t('hud.chatMenu.name')} onClose={exit.close} data-testid="name-chat-dialog">
      {exit.prompt}
      <form onSubmit={save} noValidate aria-label={t('hud.chatMenu.name')}>
        <FormRow label={t('hud.chatName.label')}>
          <Field label={t('hud.chatName.label')} name="chat-name" data-focus-first autoFocus onFocus={(e) => e.target.select()} autoComplete="off" maxLength={120} value={title}
            onChange={(e) => setTitle(e.target.value)} data-testid="chat-name-field" />
        </FormRow>
        <Refusal value={problem} />
        <WindowFoot plain away={<QuietButton onClick={exit.close}>{t('hud.chatName.cancel')}</QuietButton>}>
          <Button variant="main" type="submit" vanish={false} disabled={busy} aria-busy={busy ? 'true' : undefined} data-testid="chat-name-save">{t('hud.chatName.save')}</Button>
        </WindowFoot>
      </form>
    </Dialog>
  )
}
