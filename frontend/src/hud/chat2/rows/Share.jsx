// Share of an answer or of a document (S28 - CHAT-EXCHANGE-WINDOW, owner's picks of 6 Dec): PDF and JPG made in the
// browser from the same document the card opens (shareFiles.js), and, for a saved document, a link that only people
// signed in to the same business can open (owner: "Only my business"; no public link). The link is the History result
// view; the server checks every read of it (GET /history/results/{rid}). Copy link shares the result with the business
// first (POST /history/results/{rid}/share, the author only), so it is offered only to its author or once it is shared.
import { useContext, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Popover, useKalmex } from '@kalmex/ui/react'
import { Button, IconButton, Hint, Menu, MenuItem, Stack } from '../../../lib/kit.js'
import { createHistoryApi } from '../../../lib/historyApi.js'
import { refusal } from '../../../shell/backend/refusal.js'
import { toastRefusal } from '../../../shell/ui/refusal.jsx'
import { documentFiles, resultLink, saveFiles } from '../shareFiles.js'
import { WorkspaceContext } from '../../../shell/workspace/workspaceContext.js'
import { formatDateTime } from '../../../lib/format.js'
import { useClient } from '../ClientName.jsx'
import { clientDoc, filled } from '../clientText.js'

export function CopyButton({ text, t }) {
  const { toast } = useKalmex()
  const { client } = useClient()
  const copy = async () => {
    try { await navigator.clipboard.writeText(filled(text, client)); toast(t('hud.chat2.copied')) } catch { toastRefusal(toast, refusal(t, 'hud.chat2.copyFailed')) }
  }
  return <IconButton label={t('hud.chat2.copy')} title={t('hud.chat2.copy')} icon="copy" data-testid="chat2-copy" onClick={copy} />
}

/** doc: the document as { title, text }; result: the saved result as History reads it
 *  ({ id, shared, can_share }), or null for an answer that is no saved document; onShared(result) after Copy link
 *  shared it. */
export function ShareButton({ doc: whole, result = null, backend, onShared, viewer = false, testid = 'chat2-share' }) {
  const { t } = useTranslation()
  const { toast } = useKalmex()
  const anchor = useRef(null)
  const business = useContext(WorkspaceContext)?.workspace?.name
  const { client } = useClient()
  const doc = clientDoc(whole, client, !result)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const close = () => { setOpen(false); anchor.current?.focus?.({ preventScroll: true }) }
  const linkable = !!result && (result.shared || result.can_share)
  const file = async (kind) => {
    setBusy(true)
    try {
      // the business's own paper: its name, when this was written, who made it and the page's number
      const frame = { business: business || '', when: formatDateTime(doc.when || new Date(), { style: 'long' }), madeBy: t('hud.chat2.paper.madeBy'),
        page: (number, of) => t('hud.chat2.paper.page', { number, of }) }
      await saveFiles(await documentFiles({ ...doc, frame }, kind), doc.name)
      if (open) close()
    } catch {
      toastRefusal(toast, refusal(t, 'hud.chat2.shareFailed'))
    } finally { setBusy(false) }
  }
  const link = async () => {
    setBusy(true)
    try {
      if (!result.shared) {
        const got = await createHistoryApi(backend).shareResult(result.id, true)
        onShared?.({ ...result, shared: !!got?.shared })
        if (!got?.shared) throw new Error('not shared')
      }
      await navigator.clipboard.writeText(resultLink(result.id))
      toast(t('hud.chat2.shareLinkCopied'))
      close()
    } catch {
      toastRefusal(toast, refusal(t, 'hud.chat2.shareLinkFailed'))
    } finally { setBusy(false) }
  }
  const toggle = () => open ? close() : setOpen(true)
  return (
    <>
      {result && <CopyButton t={t} text={doc.text} />}
      <IconButton ref={anchor} label={t('hud.chat2.share')} title={t('hud.chat2.share')} icon="share" data-testid={testid} aria-haspopup="dialog"
        aria-expanded={open ? 'true' : 'false'} onClick={toggle} />
      {open ? (
        <Popover side={viewer ? 'block' : 'chat'} anchor={anchor.current} onClose={close} label={t('hud.chat2.share')} data-testid="chat2-share-menu">
          <Stack>
            <Menu label={t('hud.chat2.share')}>
              <MenuItem icon="save" disabled={busy} data-testid="chat2-share-pdf" onClick={() => file('pdf')}>{t('hud.chat2.sharePdf')}</MenuItem>
              <MenuItem icon="camera" disabled={busy} data-testid="chat2-share-jpg" onClick={() => file('jpg')}>{t('hud.chat2.shareJpg')}</MenuItem>
              {linkable ? <MenuItem icon="link" disabled={busy} data-testid="chat2-share-link" aria-describedby="chat2-share-link-note"
                onClick={link}>{t('hud.chat2.shareLink')}</MenuItem> : null}
            </Menu>
            {linkable ? <Hint id="chat2-share-link-note" data-testid="chat2-share-link-note">{t('hud.chat2.shareLinkNote')}</Hint> : null}
          </Stack>
        </Popover>
      ) : null}
    </>
  )
}
