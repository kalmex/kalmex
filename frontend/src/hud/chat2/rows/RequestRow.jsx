// One request of the chat: ONE exchange window (the kit's
// Exchange). The person's words are the window's title on the start side; Kalmex's answer fills its body in plain
// document type (its words, a document card, a status line, a failure).
// Only the document card has a frame. The foot holds the reply dot
// (model and cost). Copy and Share sit beside the speaker. Every row is drawn from the runtime's state (requestState.js) and the outbox's
// looks (outgoing.js) only; a control that posts is drawn only from the look of its place and acts only as that look
// says. The test ids the screen checks read sit on these elements.
import { ActionCards } from './ActionCards.jsx'
import { RunningLine, StopFailed, runsBehind } from '../Running.jsx'
import { UserPicture } from '../UserPicture.jsx'
import { AnswerPicture, PictureTools, SentPictures, madePictureOf } from '../PictureViews.jsx'
import { useResultVisit, visitJob } from '../../../components/history/useResultVisit.js'
import { pressedInChat } from '../../../lib/connectFromChat.js'
import { AI_FAILS as repairFailures } from '../aiResume.js'
import { useContext } from 'react'
import { repairsOf, RepairContext } from '../repairs.js'
import { OpenItemsLine, OpenItemActions, withoutCards } from './OpenItemsLine.jsx'
import { refusal } from '../../../shell/backend/refusal.js'
import { Refusal } from '../../../shell/ui/refusal.jsx'
import { Cluster, Data, Hint, Icon, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { Button, DocumentLink, Exchange } from '../../../lib/kit.js'
import { failureKeyOf, isMine, questionOf, receiptsOf } from '../requestState.js'
import { actionOutcome, gmailLink, savedSummary } from '../actionOutcome.js'
import { WORDS } from '../outgoing.js'
import { CheckingLine } from '../../chat/CheckingLine.jsx'
import { placesOf, rowLook } from '../useChatRuntime.js'
import { KalmexWords, OneLine } from './KalmexWords.jsx'
import { DroppedLines, ReplyDot, hasDot, hasDropped } from './ReplyDot.jsx'
import { StatusLine } from './StatusLine.jsx'
import { AskQuestion, ItemButtons } from './AskChoices.jsx'
import { FailedCard } from './Cards.jsx'
import { canManage } from '../../../components/account/roles.js'

// the failures that say the AI cannot answer for this business; each ends in "Add a key" and a message that is sent by itself
const AI_FAILS = repairFailures
import { shownLater } from '../documents.js'
import { DocumentCards, answerAfterDocument, documentsOf, useResult } from './OpenRows.jsx'
import { CopyButton, ShareButton } from './Share.jsx'
import { FactMark } from '../../../shell/workspace/FactReview.jsx'
import { SavedFacts } from './SavedFacts.jsx'
import { ActionsShown, actionsShownOf } from './ActionsShown.jsx'
import { closingOf, OpenNow, OpenThis } from './OpenThis.jsx'
import { MailList } from './MailList.jsx'
import { PlaceList } from './PlaceList.jsx'
import { MailDrafts } from './DraftCard.jsx'
import { ClientScope } from '../ClientName.jsx'
import { usePlaces } from '../../../shell/places/Places.jsx'
import { Described, TitleSlot } from './Titles.jsx'

const COLUMN = { display: 'flex', flexDirection: 'column', gap: '12px' }
// the person's words inside the window's title (the kit's Exchange folds them to two lines; a tap shows them all)
const USER_LINE = { display: 'inline', whiteSpace: 'pre-wrap' }

/** The reply slot the Checking line sits in: the room of one line of words, so the first words
 *  take its place without moving the composer or the earlier windows. */
function ReplySlot({ children, end, ...rest }) {
  return (
    <div data-hud="reply-slot" {...rest} style={COLUMN}>
      <OneLine end={end}>{children}</OneLine>
    </div>
  )
}

/** The person's words, as written: the title of their exchange window. */
export function PersonLine({ text, origin, pictures, backend, cid }) {
  return (
    <span data-hud="msg-user">
      {pictures?.length ? <SentPictures pictures={pictures} backend={backend} cid={cid} /> : null}
      <Data of="person" block data-testid="chat2-message" data-origin={origin || 'person'} style={USER_LINE}>{text}</Data>
    </span>
  )
}

/** The title a shared answer's PDF and JPG carry: the question's first line, at most 120 characters. */
const questionTitle = (message) => String(message || '').split('\n')[0].trim().slice(0, 120)

function RepairActions({ answer, req, onConnections, workspaceRole, t, failedKey }) {
  const live = useContext(RepairContext)
  const { open: openPlace } = usePlaces()
  const actions = repairsOf(answer)
  if (!actions.length) return null
  if (!canManage(workspaceRole) || actions.every(a => live.denied(a.target))) {
    return failedKey ? <Hint data-testid="chat2-ask-owner">{t(answer.reason_code === 'no_model' ? 'hud.ai.chat.askOwner' : 'hud.ai.chat.askAccount')}</Hint>
      : <Hint data-wrap>{t('hud.chat2.ownerAction')}</Hint>
  }
  const controls = []
  const seen = []
  let fixed = false
  for (const { target, ability, needs } of actions) {
    const connect = target === 'connect'
    const service = connect && ability && /^[a-z_]+$/.test(ability) && t(`hud.chat2.service.${ability}`, { defaultValue: '' })
    if (connect && (!onConnections || (ability && !service))) continue
    if (!connect && !['models', 'usage'].includes(target)) continue
    const key = service || target
    if (seen.includes(key)) continue
    seen.push(key)
    const models = target === 'models'
    if (live.denied(target)) {
      controls.push(<Hint key={key}>{t('hud.chat2.ownerAction')}</Hint>)
      continue
    }
    const done = connect ? live.connected(ability) : models ? live.keyAdded(needs) : target === 'usage' && live.budgetRaised
    const open = connect ? onConnections : () => openPlace(target)
    if (done) {
      fixed = true
      controls.push(<Hint key={key} data-wrap>
        {connect ? (actions.length === 1 ? t('ws.conn.state.connected') : t('hud.chat2.repair.connected', { service }))
          : t(`hud.chat2.repair.done.${target}`)}
      </Hint>)
      continue
    }
    controls.push(
      <Button key={key} compact variant={failedKey || connect ? 'main' : 'secondary'} onClick={open}
        data-testid={connect ? 'chat2-connect' : models ? 'chat2-add-key' : undefined}>
        {connect ? (service ? t('ws.conn.connectService', { service }) : t('ws.conn.title'))
          : models ? t(AI_FAILS.includes(answer.reason_code) && answer.reason_code !== 'no_model' ? 'hud.ai.line.look' : 'hud.ai.chat.addKey') : t('hud.chat2.repair.usage')}
      </Button>)
  }
  if (!controls.length) return null
  return <Cluster data-hud="card-buttons">
    {controls}
    {fixed && req.message && isMine(req, live.me) && live.ready ?
      <Button compact variant="secondary" data-testid="chat2-ask-again" onClick={() => live.repeat(req.id)}>
        {t('hud.chat2.repair.again')}
      </Button> : null}
  </Cluster>
}

function Committed({ line, openItem, onConnections, workspaceRole, req, answer, state, question, onOpen, onSend, t,
  backend, documents, chat, ownResult, rt }) {
  // the first document's saved result, read once: its card shows it, and when the answer's words begin with it (a
  // job's report saved as its result) the card stands for the report: only what follows it is drawn
  const firstId = documents.length && typeof documents[0][1].result_id === 'string' ? documents[0][1].result_id : null
  const first = useResult(backend, firstId)
  const read = useResultVisit(ownResult && jobEndedOf(answer)?.action_id, job => visitJob(backend, job))
  const words = documents.length === 1 ? answerAfterDocument(first[0], answer) : String(answer.text || '')
  const actions = backend && actionsShownOf(answer.notes)
  const notSearched = answer.notes?.find(n => n?.key === 'search.failed' && typeof n.why === 'string')?.why
  return (
    <div ref={read} data-testid="chat2-answer" data-kind={answer.kind} data-state="committed" data-request-id={req.id}
      style={COLUMN}>
      {words !== null && words.trim() ? <KalmexWords text={words} testid="chat2-answer-text" /> : null}
      <RepairActions req={req} answer={answer} onConnections={onConnections} workspaceRole={workspaceRole} t={t} />
      <MailList notes={answer.notes} t={t} />
      <OpenThis rid={req.id} notes={answer.notes} onOpen={onOpen} t={t} />
      <PlaceList notes={answer.notes} onOpen={onOpen} t={t} />
      <MailDrafts notes={answer.notes} rid={req.id} requests={state.requests} t={t} />
      <ActionCards actions={req.actions} onOpen={onOpen} mine={ownResult} backend={backend} t={t} rt={rt} />
      <AskQuestion req={req} state={state} question={question} onSend={onSend} t={t} />
      <DocumentCards documents={documents} first={firstId ? first : null} backend={backend} onOpen={onOpen} t={t} />
      {actions && <ActionsShown note={actions} backend={backend} onOpenChat={openItem} t={t} />}
      {line?.listed && !actions && <OpenItemActions line={line} t={t} onOpen={openItem} />}
      {notSearched ? <Hint data-wrap data-testid="chat2-search-failed">{t('hud.chat2.searchFailed', { why: notSearched })}</Hint> : null}
      <SavedFacts notes={answer.notes} backend={backend} chat={chat} rid={req.id} t={t} />
    </div>
  )
}

/** The end of a background job an answer tells (services/mind/jobs.py), or undefined. */
export const jobEndedOf = (answer) => answer?.notes?.find(n => n?.key === 'job.ended')

/** `kalmex`: Kalmex began this exchange itself (a background job ended); its title is no words of the person. */
function ChatExchange({ mine, kalmex, author, t, ...props }) {
  return <Exchange {...props} picture={kalmex ? <span className="hud-job-mark"><Icon name="tasks" /></span> : <UserPicture readOnly={!mine} author={author} />}
    person={kalmex ? t('hud.chat2.job.by') : mine ? t('hud.chat2.you') : t('hud.chat2.person')}
    speaker={t('hud.chat2.speaker', { lng: 'en' })} orb="/kalmex-core.png" />
}

/** Only committed words can be copied or shared. An
 *  answer with a document shares the document from its card, so a window never has two Shares. */
function ReplyTools({ req, answer, documents, t, backend, made, cid }) {
  if (!answer || !String(answer.text || '').trim()) return null
  return (
    <Cluster data-hud="reply-foot">
      <CopyButton text={answer.text} t={t} />
      {made?.id ? <PictureTools made={made} backend={backend} cid={cid} t={t} /> : !documents.length ? <ShareButton backend={backend} doc={{ title: questionTitle(req.message), text: String(answer.text || '') }} /> : null}
    </Cluster>
  )
}

function Foot({ req, dot, t, actionCount, rt, backend, mine }) {
  return (
    <>
      {dot ? <ReplyDot req={req} rt={rt} backend={backend} mine={mine} /> : null}
      {actionCount ? <Hint data-testid="chat2-actions" data-count={actionCount}>{t('hud.chat2.actions', { count: actionCount })}</Hint> : null}
    </>
  )
}

export function RequestRow({ row, rt, onConnections, checking, checkedHere, onOpen, onWork, t, workspaceRole, backend, pictures, instead = null, ready = null }) {
  const { state, out, me, actions: act } = rt
  const req = row.request
  const marks = rt.head?.marks?.filter(m => m.turn_id === req.id) || []
  const erased = marks.find(m => m.kind === 'erased')
  if (erased) return row.late ? null : (
    <Exchange data-testid="chat2-request" data-request-id={req.id} id={`chat2-request-${req.id}`}
      question={<FactMark mark={erased} />} />
  )
  const answer = req.answer
  const { view, failed, answerStop } = placesOf(state, req, out, me)
  const mine = isMine(req, me)
  const opening = state.opening?.[req.id] || closingOf(answer)
  const documents = answer ? documentsOf(req, answer, state.outputs).filter(([, output]) => !shownLater(output, req.id, state)) : []
  const line = withoutCards(rt.openItems?.[req.id])
  const openItem = (cid, rid) => act.openChat(cid, rid, { cid: rt.cid, rid: req.id })
  const answerPart = row.answerHere && answer ? (
    <Committed line={line} openItem={openItem} onConnections={onConnections ? () => { pressedInChat(rt.cid, mine ? req.id : null); onConnections() } : null} workspaceRole={workspaceRole} req={req} answer={answer} state={state} question={questionOf(state, req.id, { me })}
      onOpen={onOpen} onSend={act.send} t={t}
      backend={backend} documents={documents} rt={rt} chat={mine ? rt.cid : null} ownResult={mine} />
  ) : null
  if (row.late) {
    // the notice of a late result: its answer stands under its own question; here only a line
    // that jumps to it
    if (checking) return null
    return (
      <div data-testid="chat2-late-notice" data-request-id={req.id} data-late="true" style={COLUMN}>
        <div className="hud-kit" data-hud="reply-to">
          <Hint>{t('hud.chat2.lateReady')}</Hint>
          <Described testid="chat2-jump-title" t={t} rows={[{
            key: req.id, title: String(req.message || '').slice(0, 60),
            button: (title) => <Button variant="ghost" compact data-testid="chat2-jump" data-request-id={req.id}
              aria-description={title} onClick={() => onOpen({ jump: req.id })}>{t('hud.chat2.lateShow')}</Button>,
          }]} />
        </div>
      </div>
    )
  }
  const own = rowLook(req.id, state, out)
  const live = row.live
  // the person wrote on while this answer is written: the line above it carries its steps and its Stop, and no word says it
  const behind = runsBehind(rt, req)
  const answerStopButton = !behind && answerStop?.buttons.includes('stop') ? (
    <Button compact variant="ghost" data-testid="chat2-stop" data-stop="answer" disabled={!!answerStop.disabled}
      aria-disabled={answerStop.disabled ? 'true' : undefined} onClick={() => act.stop(req.id)}>{t('hud.chat2.stop')}</Button>
  ) : null
  const made = madePictureOf(answer, view === 'failed' ? null : state.drawing?.[req.id])
  // a picture being made shows its own quiet field: no line of words beside it
  const tools = !behind && !answer && view !== 'failed' ? (state.doing?.[req.id] || []).filter(tool => !made || tool !== 'create_picture') : []
  const doing = tools.length ? tools : null
  const readLine = doing ? <StatusLine data-testid="chat2-doing">{[...new Set(doing.map(tool => t(`hud.chat2.doing.${tool}`, { defaultValue: t('hud.chat2.doing.other') })))].join(' ')}</StatusLine> : null
  const waits = !behind && !readLine && !made && !checkedHere && (own ? own.line === 'waitingReply' : view === 'waiting')
  const source = rt.target?.cid === rt.cid && rt.target.rid === req.id && rt.target.from
  const receipts = receiptsOf(state, req.id)
  const shownInAnswer = r => answerPart && savedSummary(r) && answer?.text?.includes(r.summary)
  const answerStopFailure = answerStop?.line === 'stopFailed' ? (
    <Refusal key="asf" value={refusal(t, WORDS.stopFailed)} data-testid="chat2-stop-failed" />
  ) : null
  // it failed for the AI, and another model of theirs can answer: the one press is to go on with that one
  const other = view === 'failed' && ready && AI_FAILS.includes(req.failure?.plain_key) && failed?.buttons.includes('retryRequest') ? ready : null
  const parts = [
    made ? <AnswerPicture key="picture" made={made} backend={backend} cid={rt.cid} t={t} /> : null,
    live && !answer ? (
      <div key="live" data-testid="chat2-answer" data-kind="answer" data-state="streaming">
        <KalmexWords text={live.text} testid="chat2-answer-text" writing />
      </div>
    ) : null,
    answerStopButton ? <div key="answer-stop" data-hud="answer-stop" style={{ display: 'flex', justifyContent: 'flex-end' }}>{answerStopButton}</div> : null,
    answerStopFailure,
    !answer && req.actions?.length ? <ActionCards key="actions" actions={req.actions} onOpen={onOpen} mine={mine} backend={backend} t={t} rt={rt} /> : null,
    answerPart ? <div key="answer">{answerPart}</div> : null,
    ...receipts.map(receipt => (
      <div key={receipt.receipt_id} data-testid="chat2-action-outcome" data-receipt-id={receipt.receipt_id}>
        {savedSummary(receipt) && receipt.told?.task_id ? (
          <TaskResult receipt={receipt} shown={shownInAnswer(receipt)} onOpen={onOpen} t={t} />
        ) : shownInAnswer(receipt) ? null : receipt.kind === 'send' && receipt.told?.mail_result && receipt.summary ? (
          <MailResult receipt={receipt} shown={answerPart && answer?.text?.includes(receipt.summary)} t={t} />
        ) : <>
          {receipt.action ? <div dir="auto"><TitleSlot title={receipt.action} t={t} /></div> : null}
          <Hint data-wrap>{savedSummary(receipt)
            ? <Data of="business">{receipt.summary}</Data>
            : actionOutcome(t, receipt, workspaceRole)}</Hint>
        </>}
      </div>
    )),
    own?.line === 'noReply' || own?.line === 'usageUnavailable' ? (
      <FailedCard key="undelivered" data-testid="chat2-undelivered" data-reason={own.cause}
        words={{ title: t('chat.card.errorTitle'), text: t(WORDS[own.line]) }} chip={t('chat.card.state.failed')}>
        <Cluster data-hud="card-buttons"><ItemButtons item={own.of} buttons={own.buttons} onResend={act.resend} onDiscard={act.discard} t={t} /></Cluster>
      </FailedCard>
    ) : null,
    view === 'failed' ? (
      <Cluster key="failed" data-testid="chat2-failed">
        {other ? t('hud.chat2.failure.anotherReady') : failureKeyOf(req) ? t(failureKeyOf(req)) : t(`hud.chat2.failure.${(req.failure && req.failure.plain_key) || 'failed'}`,
          { defaultValue: t('hud.chat2.failure.failed') })}
        {view === 'failed' && AI_FAILS.includes(req.failure?.plain_key) ? (
          Object.values(state.requests).some((r) => r.seq > req.seq) ? null     // a later request exists: this one is no longer the waiting one
          : other ? <Cluster data-hud="card-buttons">
            <Button compact variant="main" data-testid="chat2-answer-with" onClick={() => act.retry(req)}>{t('hud.chat2.answerWith', { model: other })}</Button></Cluster>
          : <>
            <RepairActions req={req} answer={{ reason_code: req.failure.plain_key }} failedKey workspaceRole={workspaceRole} t={t} />
            {req.failure.plain_key !== 'no_model' && failed?.buttons.includes('retryRequest') ? <Cluster data-hud="card-buttons">
              <Button compact variant="secondary" data-testid="chat2-retry" onClick={() => act.retry(req)}>{t('hud.chat2.many.retry')}</Button></Cluster> : null}
          </>
        ) : failed?.buttons.includes('retryRequest') ? <Cluster data-hud="card-buttons">
          <Button compact variant="secondary" data-testid="chat2-retry" onClick={() => act.retry(req)}>{t('hud.chat2.many.retry')}</Button></Cluster> : null}
      </Cluster>
    ) : null,
  ].filter(Boolean)
  // an answer that failed has a dot too: its steps show where
  const dot = (!answer || row.answerHere) && (hasDot(req) || (mine && view === 'failed'))
  const foot = !checking && (dot || receipts.length) ? (
    <Foot actionCount={receipts.length} req={req} dot={dot} t={t} rt={rt} backend={backend} mine={mine} />
  ) : null
  const replyTools = !checking && row.answerHere && answer ? (
    <ReplyTools req={req} answer={answer} documents={documents} t={t} backend={backend} made={made} cid={rt.cid} />
  ) : null
  return <ClientScope id={req.id} backend={backend} answer={answer?.text}>
    <ChatExchange mine={mine} kalmex={req.origin === 'schedule'} author={req.authorId} t={t} tools={replyTools} writing={!!live && !answer && !checking}
      data-testid="chat2-request" data-request-id={req.id} data-seq={req.seq} data-state={req.state || 'received'}
      id={`chat2-request-${req.id}`} tabIndex={-1} data-view={view} data-mine={mine}
      question={<>
        {!!source && rt.head?.id === rt.cid && rt.head?.title && <Cluster>
          <Hint data-wrap>{t('hud.chat2.openItems.sourceIn')} <bdi data-testid="chat2-open-item-source">{rt.head.title}</bdi></Hint>
          <Button compact variant="ghost" data-testid="chat2-return" onClick={() => act.openChat(source.cid, source.rid)}>
            {t('hud.chat2.openItems.back')}</Button>
        </Cluster>}
        {req.origin === 'schedule' ? <span data-testid="chat2-message" data-origin="schedule"><Data of="business">{req.message}</Data></span>
          : <PersonLine text={req.message} origin={req.origin} pictures={pictures} backend={backend} cid={rt.cid} />}
      </>}
      marks={marks.length > 0 && <Cluster>
          {marks.map(mark => <FactMark key={mark.fact_id} mark={mark} me={me} backend={backend} onDone={act.refreshHead} />)}
        </Cluster>}
      line={<RunningLine req={req} rt={rt} backend={backend} t={t} />}
      foot={foot}>
      <StopFailed req={req} t={t} />
      {checking ? <ReplySlot end={answerStopButton}>
        {readLine || <CheckingLine visible={checking.visible} t={t} />}
      </ReplySlot> : null}
      {checking ? answerStopFailure : null}
      {!checking && parts.length ? (
        <div data-hud="msg-kalmex" data-request-id={req.id} data-state={answer ? 'done' : live ? 'streaming' : req.state || 'received'}
          style={{ ...COLUMN, gap: 'var(--k-gap-row)', minWidth: 0 }}>
          {parts}
          {dot && hasDropped(req, state) ? <div data-hud="reply-dropped"><DroppedLines req={req} state={state} instead={mine ? instead : null} /></div> : null}
        </div>
      ) : null}
      {mine && opening ? <OpenNow rid={req.id} at={opening} onOpen={onOpen} /> : null}
      {!checking && line && !line.listed ? (
        <OpenItemsLine line={line} t={t} onOpen={openItem}
          onWork={onWork} onDismiss={() => act.dismissReminder(req.id)} />
      ) : null}
      {!checking ? readLine : null}
      {!checking && waits ? <StatusLine data-testid="chat2-waiting">{t(WORDS.waitingReply)}</StatusLine> : null}
    </ChatExchange>
  </ClientScope>
}

/** An item at its own outbox row (its request is not in the stream yet): the person's line with "Sending" (or the
 *  Checking line), or the error card with Retry and Remove. */
export function UnconfirmedRow({ look, checking, rt, t, backend }) {
  const item = look.of
  const sending = look.line === 'sending'
  const failed = look.buttons.includes('retry')
  return (
    <ChatExchange t={t} mine={!item.adopted} data-testid="chat2-request" data-request-id={item.id} data-outbox="true" data-view={failed ? 'failed' : 'sending'}
      data-mine={!item.adopted} question={<PersonLine text={item.message} origin={item.origin} backend={backend} cid={rt.cid}
        pictures={(item.pictures || []).map(id => ({ id, name: '' }))} />}>
      <div data-testid="chat2-outbox" data-request-id={item.id} data-state={sending ? 'sending' : failed ? 'not_sent' : 'ended'} style={COLUMN}>
        {sending ? (
          // a message of this composer says nothing for 1,200 ms, then Checking (with Remove)
          checking ? <ReplySlot data-testid="chat2-sending-line" end={checking.visible
            ? <ItemButtons item={item} buttons={look.buttons} onResend={rt.actions.resend} onDiscard={rt.actions.discard} t={t} /> : null}>
            <CheckingLine visible={checking.visible} t={t} />
          </ReplySlot> : (
            <StatusLine data-testid="chat2-sending-line" end={<ItemButtons item={item} buttons={look.buttons} onResend={rt.actions.resend}
              onDiscard={rt.actions.discard} t={t} />}><span data-testid="chat2-sending">{t(WORDS.sending)}</span></StatusLine>
          )
        ) : failed ? (
          <FailedCard data-testid="chat2-undelivered" data-reason={look.cause} chip={t('chat.card.state.notSent')}
            words={{ title: t('chat.card.errorTitle'), text: t(WORDS[look.line]) }}>
            <Cluster data-hud="card-buttons"><ItemButtons item={item} buttons={look.buttons} onResend={rt.actions.resend}
              onDiscard={rt.actions.discard} t={t} /></Cluster>
          </FailedCard>
        ) : look.line ? <Hint>{t(WORDS[look.line])}</Hint> : null}
      </div>
    </ChatExchange>
  )
}

function TaskResult({ receipt, shown, onOpen, t }) {
  const target = { taskId: receipt.told.task_id, dueDay: receipt.told.due_day }
  return <>
    {!shown && <div dir="auto"><Data of="business">{receipt.summary}</Data></div>}
    <WindowFoot plain data-hud="card-buttons" away={target.dueDay ? (
      <QuietButton data-testid="chat2-task-calendar" onClick={() => onOpen({ ...target, addCalendar: true })}>{t('hud.tasks.addCalendar')}</QuietButton>
    ) : (
      <QuietButton data-testid="chat2-task-day" onClick={() => onOpen({ ...target, editDate: true })}>{t('hud.tasks.askDay')}</QuietButton>
    )}>
      <Button compact variant="main" data-testid="chat2-task-go" onClick={() => onOpen(target)}>
        {t('hud.tasks.go')}
      </Button>
    </WindowFoot>
  </>
}

function MailResult({ receipt, shown, t }) {
  const href = gmailLink(receipt)
  if (shown && !href) return null
  return (
    <Hint data-wrap>
      {!shown && <Data of="business">{receipt.summary}</Data>}
      {href ? <> <DocumentLink data-testid="chat2-gmail" href={href}>{t('chat.openGmail')}</DocumentLink></> : null}
    </Hint>
  )
}
