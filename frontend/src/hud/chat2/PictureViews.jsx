// The pictures of the chat on the screen: the small previews in the composer (each with an x), the small
// pictures of a sent message and the large picture that opens from one. The words are the person's file names: shown as
// data, never as words of Kalmex.
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, Dialog, IconButton, Picture, useKalmex } from '@kalmex/ui/react'
import { a, ah, c } from '../tokens.js'
import { refusal } from '../../shell/backend/refusal.js'
import { toastRefusal } from '../../shell/ui/refusal.jsx'
import { savePicture, sharePicture } from './pictureFile.js'
import { pictureFile, pictureUrl } from './pictures.js'

/** The address of a stored picture, once read (null while it loads or when it cannot be read). */
export function usePictureUrl(backend, cid, id, local = null) {
  const [url, setUrl] = useState(local)
  useEffect(() => {
    if (local || !backend || !cid || !id) return undefined
    let live = true
    pictureUrl(backend, cid, id).then((u) => { if (live) setUrl(u) }, () => {})
    return () => { live = false }
  }, [backend, cid, id, local])
  return url
}

const BOX = { width: 44, height: 44, borderRadius: 6, objectFit: 'cover', display: 'block', background: a('fg', 0.06) }

function DocumentPreview({ item, compact = false }) {
  const { t } = useTranslation()
  return (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center', maxWidth: compact ? undefined : 260, paddingInlineEnd: 24, fontSize: compact ? 10 : 12, color: c('text') }}>
      {item.thumbnail ? <img alt="" src={'data:image/jpeg;base64,' + item.thumbnail} style={{ ...BOX, objectFit: 'contain' }} /> : null}
      <div style={compact ? { display: 'flex', gap: 5, whiteSpace: 'nowrap', alignItems: 'center' } : { minWidth: 0 }}>
        <div dir="auto" style={{ overflowWrap: 'anywhere', fontWeight: 600 }}><Data of="person">{item.name}</Data></div>
        {item.confirm ? <>
          <div style={{ marginBlock: '2px 6px' }}>{t('hud.chat.pdfAsk', { count: item.page_count })}</div>
          <Button compact variant="ghost" vanish={false} onClick={item.confirm}>{t('hud.chat.pdfYes')}</Button>
        </> : <div style={{ color: c('slate-light') }}>{item.size != null ? t('hud.chat.fileBytes', { count: item.size }) : t(item.page_count === 1 ? 'hud.chat.pdfPage' : 'hud.chat.pdfPages', { count: item.page_count })}</div>}
      </div>
    </div>
  )
}

/** One preview in the composer: the picture, its state, and the x. */
export function ComposerPicture({ item, backend, cid, onRemove }) {
  const { t } = useTranslation()
  const url = usePictureUrl(backend, cid, item.page_count || item.size != null ? null : item.id, item.preview)
  const state = item.state
  const compact = item.size != null
  return (
    <div data-testid="chat-picture" data-state={state} style={{ position: 'relative', flex: 'none', ...(compact ? { padding: '4px 8px', borderRadius: 6, background: a('fg', 0.04) } : {}), opacity: state === 'uploading' ? 0.6 : 1 }}
      title={state === 'failed' ? t('hud.chat.pictureFailed', { name: item.name }) : state === 'uploading' ? t('hud.chat.pictureUploading', { name: item.name }) : t('hud.chat.pictureSent', { name: item.name })}>
      {item.page_count || item.size != null ? <DocumentPreview item={item} compact={compact} /> : url ? <img src={url} alt={t('hud.chat.pictureSent', { name: item.name })} style={{ ...BOX, border: `1px solid ${state === 'failed' ? c('send-error') : ah('cyan', '33')}` }} />
        : <div style={{ ...BOX, border: `1px solid ${state === 'failed' ? c('send-error') : ah('cyan', '33')}` }} />}
      <button type="button" data-testid="chat-picture-remove" aria-label={t(item.size != null ? 'hud.chat.removeAttachment' : 'hud.chat.pictureRemove', { name: item.name })} onClick={onRemove}
        style={{ position: 'absolute', top: compact ? 2 : -6, insetInlineEnd: compact ? 4 : -6, width: 18, height: 18, borderRadius: 9, border: 'none', cursor: 'pointer',
          background: c('chip-x-file'), color: c('shade'), fontSize: 12, lineHeight: '18px', padding: 0 }}>×</button>
    </div>
  )
}

/** The pictures sent with one message, small, above its words; one opens large. */
export function SentPictures({ pictures, backend, cid }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(null)
  if (!pictures?.length) return null
  return (
    <>
      <div data-testid="chat-sent-pictures" style={{ display: 'flex', flexWrap: 'wrap', gap: 6, justifyContent: 'flex-end', marginBottom: 6 }}>
        {pictures.map((p) => <Thumb key={p.id} picture={p} backend={backend} cid={cid} onOpen={() => setOpen(p)} t={t} />)}
      </div>
      {open ? <Large picture={open} backend={backend} cid={cid} onClose={() => setOpen(null)} /> : null}
    </>
  )
}

function Thumb({ picture, backend, cid, onOpen, t }) {
  const url = usePictureUrl(backend, cid, picture.page_count || picture.size != null ? null : picture.id)
  if (picture.page_count || picture.size != null) return <DocumentPreview item={picture} />
  return (
    <button type="button" data-testid="chat-sent-picture" aria-label={t('hud.chat.pictureOpen', { name: picture.name })} onClick={onOpen}
      style={{ padding: 0, border: 'none', background: 'none', cursor: 'zoom-in' }}>
      {url ? <img src={url} alt={t('hud.chat.pictureSent', { name: picture.name })} style={{ ...BOX, width: 72, height: 72 }} /> : <div style={{ ...BOX, width: 72, height: 72 }} />}
    </button>
  )
}

function Large({ picture, title, alt, backend, cid, onClose }) {
  const { t } = useTranslation()
  const url = usePictureUrl(backend, cid, picture.id)
  const sent = t('hud.chat.pictureSent', { name: picture.name })
  return (
    <Dialog title={title || sent} reading onClose={onClose} data-testid="chat-picture-large">
      {url ? <img src={url} alt={alt || sent} style={{ maxWidth: '100%', maxHeight: '70vh', display: 'block', margin: '0 auto', objectFit: 'contain', background: 'var(--k-print-paper)' }} /> : null}
    </Dialog>
  )
}

/** The picture an answer made: the note of a stored answer, else what the server says while it is made. */
export const madePictureOf = (answer, drawing) => (answer ? (answer.notes || []).find(n => n?.key === 'picture' && n.id && n.width && n.height) : drawing) || null

/** The picture of an answer, above its words: a quiet field of its shape from the first moment, then the picture. */
export function AnswerPicture({ made, backend, cid, t }) {
  const [large, setLarge] = useState(false)
  const url = usePictureUrl(backend, cid, made.id)
  return <>
    <Picture data-testid="chat-made-picture" src={url} alt={made.about || made.name || ''} width={made.width} height={made.height}
      open={t('hud.chat.pictureLarge')} waiting={t('hud.chat2.doing.create_picture')} onOpen={() => setLarge(true)} />
    {large ? <Large picture={made} alt={made.about} title={titleOf(made)} backend={backend} cid={cid} onClose={() => setLarge(false)} /> : null}
  </>
}

const titleOf = made => String(made.name || '').replace(/\.\w+$/, '')

/** Save and Share of a made picture, beside the answer's own Copy: the file as the AI company gave it. */
export function PictureTools({ made, backend, cid, t }) {
  const { toast } = useKalmex()
  const [busy, setBusy] = useState(false)
  const act = (does, failed) => async () => {
    setBusy(true)
    try {
      if (await does(await pictureFile(backend, cid, made.id), made.name) === 'copied') toast(t('hud.chat.pictureCopied'))
    } catch { toastRefusal(toast, refusal(t, failed)) } finally { setBusy(false) }
  }
  return <>
    <IconButton label={t('hud.chat.pictureSave')} title={t('hud.chat.pictureSave')} icon="save" disabled={busy} data-testid="chat-picture-save"
      onClick={act(savePicture, 'hud.chat.pictureSaveFailed')} />
    <IconButton label={t('hud.chat2.share')} title={t('hud.chat2.share')} icon="share" disabled={busy} data-testid="chat-picture-share"
      onClick={act(sharePicture, 'hud.chat2.shareFailed')} />
  </>
}
