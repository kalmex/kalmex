// The documents of an answer as document cards (S28 - CHAT-EXCHANGE-WINDOW, owner's pick of 6 Dec: a report or a long
// work result is a document card: its title, its first lines, Open, Copy, PDF, Share), inside the request's exchange window. Each
// card reads its saved result (GET /history/results/{id}, the same read as the History screen's result view and
// the Open dialog): the first lines, Open and Share (PDF, JPG, the business-only link) all come from that one document.
import { SearchProof } from '../SearchProof.jsx'
import { useResultVisit, visitResult } from '../../../components/history/useResultVisit.js'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, Dialog, Hint, Note, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { Button, Cluster, DocCard, Markdown } from '../../../lib/kit.js'
import { firstLines } from '../documents.js'
import { canRetryRead } from '../../../shell/backend/readJson.js'
import { createHistoryApi } from '../../../lib/historyApi.js'
import { ChatOutcome } from '../../../components/ChatOutcome.jsx'
import { usePlaces } from '../../../shell/places/Places.jsx'
import { TitleSlot } from './Titles.jsx'
import { ShareButton } from './Share.jsx'
import { ClientScope } from '../ClientName.jsx'
export { answerAfterDocument } from '../documents.js'

/** The documents of an answer, one per id: its own outputs, then each saved output (in place of the one it revises). */
export function documentsOf(req, answer, outputs) {
  const list = []
  const put = (id, o) => {
    const at = list.findIndex(([known]) => known === id)
    if (at >= 0) list[at] = [id, o]
    else list.push([id, o])
  }
  for (const o of answer.outputs.filter(x => typeof x?.id === 'string')) put(o.id, o)
  const saved = Object.values(outputs).filter(o => o.requestId === req.id && typeof o.title === 'string')
  for (const output of saved) put(output.output_id, output)
  const revised = saved.map(output => output.revision_of)
  return list.filter(([id]) => !revised.includes(id))
}

// ------------------------------------------------------------------ the saved result of a document

/** One read of a saved result: { state: 'open', value } or { state: 'unavailable' | 'failed', outcome }. Nothing is
 *  kept between reads: a card reads its result when it is drawn, the Open dialog when it opens. */
function readResult(backend, id, signal) {
  let read
  try { read = createHistoryApi(backend).openResult(id, signal) } catch { read = Promise.resolve({ state: 'failed' }) }
  return Promise.resolve(read).then(o => (o && o.state === 'open' ? { state: 'open', value: o.value } : { state: o?.state || 'failed', outcome: o }),
    () => ({ state: 'failed' }))
}

/** The saved result of a document: { state: 'none' | 'loading' | 'open' | 'unavailable' | 'failed', value }, and
 *  update(value) after Share changed it. */
export function useResult(backend, id) {
  const [got, setGot] = useState(() => ({ state: id && backend ? 'loading' : 'none' }))
  useEffect(() => {
    if (!id || !backend) { setGot({ state: 'none' }); return undefined }
    const controller = new AbortController()
    setGot({ state: 'loading' })
    readResult(backend, id, controller.signal).then(o => { if (!controller.signal.aborted) setGot(o) })
    return () => controller.abort()
  }, [backend, id])
  return [got, (value) => setGot({ state: 'open', value })]
}

function DocumentActions({ id, doc, title, backend, onRead, viewer = false }) {
  return <ShareButton backend={backend} viewer={viewer} testid={viewer ? 'chat2-viewer-share' : 'chat2-document-share'}
    doc={{ title: doc.title || title, text: doc.answer, when: doc.completed_at }} result={{ id, shared: !!doc.shared, can_share: !!doc.can_share }}
    onShared={r => onRead({ ...doc, shared: r.shared })} />
}

/** One document of an answer: its card, reading its saved result once. */
export function DocumentCard({ id, output, read, onRead, backend, onOpen, t }) {
  const title = String(output.title ?? '')
  const doc = read.state === 'open' ? read.value : null
  const resultId = typeof output.result_id === 'string' ? output.result_id : null
  const lines = doc ? firstLines(doc.answer, title) : ''
  return <ClientScope id={'result:' + resultId} backend={backend} answer={doc?.answer}>
    <DocCard data-testid="chat2-document" data-output-id={id} data-kind={output.kind} data-read={read.state}
      title={<span data-testid="chat2-open-title" dir="auto"><TitleSlot title={title} t={t} /></span>}
      lines={lines ? <Data of="model" block data-testid="chat2-document-lines">{lines}</Data> : null}
      open={{ onClick: () => onOpen({ resultId }), disabled: !resultId, 'aria-label': t('hud.chat2.open'), 'aria-description': title, 'data-testid': 'chat2-open',
        'data-output-id': id, 'data-kind': output.kind }}
      actions={doc && <DocumentActions id={resultId} doc={doc} title={title} backend={backend} onRead={onRead} />} />
  </ClientScope>
}

/** The card of a document that is not the answer's only one (each reads its own result). */
function OwnDocumentCard(props) {
  const [read, onRead] = useResult(props.backend, typeof props.output.result_id === 'string' ? props.output.result_id : null)
  return <DocumentCard {...props} read={read} onRead={onRead} />
}

/** The documents of an answer as cards. `first`: the read of the first document's result, made by the answer (it decides
 *  whether the answer's words are that document). */
export function DocumentCards({ documents, first, backend, onOpen, t }) {
  if (!documents.length) return null
  return documents.map(([id, o], i) => (i === 0 && first
    ? <DocumentCard key={id} id={id} output={o} read={first[0]} onRead={first[1]} backend={backend} onOpen={onOpen} t={t} />
    : <OwnDocumentCard key={id} id={id} output={o} backend={backend} onOpen={onOpen} t={t} />))
}

export function ResultView({ backend, resultId, onClose }) {
  const { t } = useTranslation()
  const { open } = usePlaces()
  const [result, setResult] = useState(null)
  const report = useResultVisit(result?.mine && result.work_id, work => visitResult(backend, work))
  const [failed, setFailed] = useState(false)
  const [gone, setGone] = useState(null)       // the one outcome of a Result that cannot be given (lib/chatOutcome.js)
  useEffect(() => {
    if (failed) return
    const controller = new AbortController()
    readResult(backend, resultId, controller.signal).then(o => {
      if (controller.signal.aborted) return
      if (o.state === 'open') setResult(o.value)
      else if (o.state === 'unavailable') setGone(o.outcome)
      else setFailed({ error: o.outcome?.error })
    })
    return () => controller.abort()
  }, [backend, resultId, failed])
  return (
    <Dialog reading title={result && result.title ? <Data of="model">{result.title}</Data> : t('hud.chat2.document')} onClose={onClose} data-testid="history-open">
      {gone ? <ChatOutcome outcome={gone} onOpenTrash={() => { onClose(); open('chats:trash') }} />
        : failed ? <>
          <Note>{t('hud.chat2.documentFailed')}</Note>
          <WindowFoot plain away={<QuietButton onClick={onClose}>{t('history.back')}</QuietButton>}>
            {canRetryRead(failed.error) && <Button variant="main" onClick={() => setFailed(false)}>{t('history.tryAgain')}</Button>}
          </WindowFoot>
        </> : result ? <ClientScope id={'result:' + resultId} backend={backend} answer={result.answer}>
          <Cluster>
            <DocumentActions viewer id={resultId} doc={result} title={t('hud.chat2.document')} backend={backend} onRead={setResult} />
          </Cluster>
          <div ref={report} data-testid="chat2-document-text" dir="auto">
            <Markdown of="model" text={String(result.answer || '')} />
            <SearchProof result={result} backend={backend} />
          </div>
        </ClientScope>
        : <Hint>{t('hud.chat2.loading')}</Hint>}
    </Dialog>
  )
}
