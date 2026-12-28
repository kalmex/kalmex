// One request of the chat: ONE exchange window (S28 - CHAT-EXCHANGE-WINDOW, owner's picks of 6 Dec; the kit's
// Exchange). The person's words are the window's title on the start side; Kalmex's answer fills its body in plain
// document type (its words, a document card, the status line of its work, a part asking approval, a failure).
// Only the document card has a frame. The foot holds the reply dot
// (model and cost). Copy and Share sit beside the speaker. Every row is drawn from the runtime's state (requestState.js) and the outbox's
// looks (outgoing.js) only; a control that posts is drawn only from the look of its place and acts only as that look
// says. The test ids of tools/acceptance/SELECTORS.md sit on these elements.
import { ActionCards } from './ActionCards.jsx'
import { RunningLine, StopFailed, runsBehind } from '../Running.jsx'
import { UserPicture } from '../UserPicture.jsx'
import { AnswerPicture, PictureTools, SentPictures, madePictureOf } from '../PictureViews.jsx'
import { FoundSoFar, SearchProof } from '../SearchProof.jsx'
import { useResultVisit, visitJob, visitResult } from '../../../components/history/useResultVisit.js'
import { pressedInChat } from '../../../lib/connectFromChat.js'
import { AI_FAILS as repairFailures } from '../aiResume.js'
import { useContext, useState } from 'react'
import { repairsOf, RepairContext } from '../repairs.js'
import { OpenItemsLine, OpenItemActions, withoutCards } from './OpenItemsLine.jsx'
import { refusal } from '../../../shell/backend/refusal.js'
import { formatMoneyByKind } from '../../../lib/format.js'
import { createFormats } from '../../../shell/i18n/format.js'
import { reconnectNotices } from '../../../shell/workspace/connectionsClient.js'
import { Refusal } from '../../../shell/ui/refusal.jsx'
import { Cluster, Data, Hint, Icon, WindowFoot, QuietButton, Picks, Pick } from '@kalmex/ui/react'
import { Button, DocumentLink, Exchange } from '../../../lib/kit.js'
import { lookedUpLine } from '../lookedUp.js'
import { actionRowsOf, ceilingOf, confirmationOf, settledWorkCost, failureKeyOf, isMine, openApprovals, questionOf, waitsForReplyOf, workDefaultFallbackOf, workDone } from '../requestState.js'
import { actionOutcome, gmailLink, savedSummary } from '../actionOutcome.js'
import { WORDS } from '../outgoing.js'
import { modelName } from '../../chat/models.js'
import { CheckingLine } from '../../chat/CheckingLine.jsx'
import { approvalPlace, placesOf, rowLook } from '../useChatRuntime.js'
import { KalmexWords, OneLine } from './KalmexWords.jsx'
import { DroppedLines, ReplyDot, hasDot, hasDropped } from './ReplyDot.jsx'
import { StatusLine } from './StatusLine.jsx'
import { AskChoices, ItemButtons } from './AskChoices.jsx'
import { ApprovalCard, FailedCard, ReconnectAction, StandingLines } from './Cards.jsx'
import { actionText } from '../actionText.js'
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
import { sentHere } from '../openTabs.js'
import { MailDrafts, WordsWithDrafts } from './DraftCard.jsx'
import { ClientScope } from '../ClientName.jsx'
import { usePlaces } from '../../../shell/places/Places.jsx'
import { Described, TitleSlot } from './Titles.jsx'

const ceilings = createFormats({ country: 'US' })
const COLUMN = { display: 'flex', flexDirection: 'column', gap: '12px' }
// the person's words inside the window's title (the kit's Exchange folds them to two lines; a tap shows them all)
const USER_LINE = { display: 'inline', whiteSpace: 'pre-wrap' }

/** The reply slot the Checking line sits in (the owner's ruling): the room of one line of words, so the first words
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

// The answer's notes are its typed record (kind and code), kept on the answer as data (data-held). What the person has to
// know is a line of the answer's own text.
const heldOf = (answer) => (answer.notes || []).filter(n => n && typeof n === 'object' && n.kind).length

// the words, with their drafts drawn as draft cards when the answer holds one
function ReleasedAnswer({ answer, t }) {
  return <WordsWithDrafts answer={answer} testid="chat2-answer-text" t={t} />
}

// The guide's windows by the guide entry's screen id (backend/services/brain/data/local_guide.json); a screen with no window
// here is told in words (its `where`), never a dead button. The button comes from the server's note, never the model's words.
// a key is added in the AI models window, over the chat the person is in: the first setup page is only for the first setup
const GUIDE_WINDOWS = new Map(Object.entries({
  'ai-models': 'models', connections: 'connections', businesses: 'businesses', workspace: 'businesses',
  'system-check': 'system-check', 'system-service': 'service', 'system-update': 'system-update',
  'settings-profile': 'settings:profile', 'settings-region': 'settings:region',
  'settings-connections': 'connections', 'settings-advanced': 'settings:advanced',
  'business-profile': 'settings:business-profile', customers: 'settings:business-profile:customers', 'brain-stats': 'settings:speed', settings: 'settings',
  'agent-settings': 'agent', 'action-log': 'actions', facts: 'facts', background: 'background', usage: 'usage',
  tasks: '/tasks', deck: '/deck', history: '/history', recovery: '/recovery',        // full pages, by their address
  security: 'security', 'security-two-step': 'security:two-step', 'security-devices': 'security:devices',
  'security-methods': 'security:methods', work: 'work', chats: 'chats', 'chat-trash': 'chats:trash',
}))

/** Under a talk-only answer (S10.33 E5): the button to the screen of the picked entry and "Add a key". Server-built.*/
function GuideActions({ notes, workspaceRole, t, cloud: cloudKey }) {
  const note = (notes || []).find(n => n && n.key === 'local.guide')
  const cloud = note?.window ? null : cloudKey         // a cloud model already answered: the button only opens the window
  const { open: openPlace } = usePlaces()
  const [sent, setSent] = useState(null)               // null, 'sending', 'sent', 'failed': the server decides "once"
  if (!note) return null
  // "Do this with a cloud model" (E5 point 6): shown when a cloud key works; the press asks the server, which sends the
  // stored message once (the same press again, in this tab or another, is the same request)
  const press = async () => {
    setSent('sending')
    try {
      const r = await cloud.backend.request(`/brain/v2/chats/${encodeURIComponent(cloud.cid)}/requests/${encodeURIComponent(cloud.rid)}/cloud`, { method: 'POST' })
      const got = r.ok ? await r.json().catch(() => null) : null
      const { sent: sentNow, reason: said, request_id: id } = got || {}          // the route's own answer, not a fact of an item
      if (sentNow && id) sentHere(id)
      setSent(sentNow || said === 'already_sent' ? 'sent' : 'failed')
    } catch { setSent('failed') }
  }
  const target = GUIDE_WINDOWS.get(note.screen)
  const open = note.label && target
  const addKey = note.add_key && !cloud && canManage(workspaceRole)
  return (
    <div data-testid="chat2-guide-actions">
      {open || cloud || addKey ? <Cluster data-hud="card-buttons">
        {open ? <Button compact variant="secondary" data-testid="chat2-guide-open" onClick={() => openPlace(target)}>{t('hud.ai.guide.open', { screen: note.label })}</Button> : null}
        {cloud ? <QuietButton data-testid="chat2-guide-cloud" disabled={sent === 'sending' || sent === 'sent'} onClick={press}>{t('hud.ai.guide.cloud')}</QuietButton> : null}
        {addKey ? <Button compact variant="main" data-testid="chat2-add-key-guide" onClick={() => openPlace('models')}>{t('hud.ai.chat.addKey')}</Button> : null}
      </Cluster> : null}
      {note.label && !target && note.where ? <Hint data-testid="chat2-guide-where"><Data of="business">{note.where}</Data></Hint> : null}
      {sent === 'sent' ? <Hint data-testid="chat2-guide-cloud-sent">{t('hud.ai.guide.cloudSent')}</Hint> : null}
      {sent === 'failed' ? <Hint data-testid="chat2-guide-cloud-failed">{t('hud.ai.guide.cloudFailed')}</Hint> : null}
    </div>
  )
}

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
    if (!connect && !['models', 'usage', 'agent'].includes(target)) continue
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
          : models ? t(AI_FAILS.includes(answer.reason_code) && answer.reason_code !== 'no_model' ? 'hud.ai.line.look' : 'hud.ai.chat.addKey') : target === 'usage' ? t('hud.chat2.repair.usage') : t('hud.chat2.repair.agent')}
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

function RepeatActions({ req, state, me, onSend, t }) {
  if (!onSend || !isMine(req, me) || req.answer?.writtenBy !== 'conversation') return null
  const note = req.answer.notes?.find(n => n?.repeat === 'same' || Array.isArray(n?.which))
  if (!note) return null
  const send = (id, label) => onSend(label, 0, { regenerate: id })
  if (note.repeat === 'same') {
    const label = t('hud.chat2.writeAgain')
    return <Cluster><Button compact variant="main" vanish={false}
      onClick={() => send(req.id, label)}>{label}</Button></Cluster>
  }
  const rows = note.which.map(id => state.requests[id])
  if (rows.length !== 2 || rows[0] === rows[1] || rows.some(r =>
    !isMine(r, me) || r.seq >= req.seq || r.answer?.writtenBy !== 'conversation' || !r.answer.text)) return null
  return <Picks label={req.answer.text}>{rows.map((row, index) => {
    const label = index ? t('hud.chat2.mainWork') : t('hud.chat2.latestReply')
    const text = row.answer.text.trim().replace(/\s+/g, ' ')
    const words = text.split(' ', 5)
    while (words.length > 1 && words.join(' ').length > 26) words.pop()
    const opening = Array.from(words.join(' ')).slice(0, 26).join('')
    const excerpt = opening.length < text.length ? opening + '…' : opening
    return <Pick key={row.id} onClick={() => send(row.id, label)} note={<bdi><q><Data of="model">{excerpt}</Data></q></bdi>}>{label}</Pick>
  })}</Picks>
}

function Committed({ line, openItem, me, onConnections, cloud, workspaceRole, req, answer, state, options, ask, question, onOpen, onTap, onSend, onResend, onDiscard, onReconnect, t, formats,
  backend, documents, chat, place, ownResult, retry, rt }) {
  const notices = reconnectNotices((answer.notes || []).filter(n => n?.key === 'work.connection_notice').map(n => n.notice))
  const refused = answer.kind === 'cannot' && notices.length > 0
  // the first document's saved result, read once: its card shows it, and when the answer's words begin with it (a
  // work's report saved as its result) the card stands for the report: only what follows it is drawn (DECISIONS Q1)
  const firstId = documents.length && typeof documents[0][1].result_id === 'string' ? documents[0][1].result_id : null
  const first = useResult(backend, firstId)
  const job = jobEndedOf(answer)?.action_id
  const read = useResultVisit(ownResult && (job || (!documents.length && workDone(state.work[req.workItemId]) && req.workItemId)),
    work => (job ? visitJob(backend, work) : visitResult(backend, work)))
  const words = documents.length === 1 ? answerAfterDocument(first[0], answer) : String(answer.text || '')
  // The committed reason and ability identify the missing service. Never infer one from the model's prose.
  const missing = answer.cannot?.reason_code === 'not_connected'
  const repair = missing || answer.notes?.some(n => n?.key === 'chat.action')
  const actions = backend && actionsShownOf(answer.notes)
  const notSearched = answer.notes?.find(n => n?.key === 'search.failed' && typeof n.why === 'string')?.why
  return (
    <div ref={read} data-testid="chat2-answer" data-kind={answer.kind} data-state="committed" data-request-id={req.id}
      data-held={heldOf(answer) || undefined} style={COLUMN}>
      {answer.kind === 'failed' ? (
        <Cluster data-testid="chat2-failed-answer">
          <Data of="model" data-testid="chat2-answer-text">{answer.text || t('hud.chat2.failure.failed')}</Data>
          {retry && <Button compact onClick={retry}>{t('hud.chat2.many.retry')}</Button>}
        </Cluster>
      ) : !refused && words !== null && words.trim() ? (
        <ReleasedAnswer answer={words === answer.text ? answer : { ...answer, text: words }} t={t} />
      ) : null}
      <RepairActions req={req} answer={answer} onConnections={onConnections} workspaceRole={workspaceRole} t={t} />
      <MailList notes={answer.notes} t={t} />
      <OpenThis rid={req.id} notes={answer.notes} onOpen={onOpen} t={t} />
      <PlaceList notes={answer.notes} onOpen={onOpen} t={t} />
      {!refused && !repair && answer.cannot?.reason_code ? (
        <Hint data-wrap data-testid="chat2-cannot-reason">{actionOutcome(t, answer.cannot, workspaceRole)}</Hint>
      ) : null}
      {notices.map(notice => <ReconnectAction key={notice.connection_id} notice={notice} refused={refused} onReconnect={onReconnect} t={t} />)}
      <MailDrafts notes={answer.notes} rid={req.id} requests={state.requests} t={t} />
      <ActionCards actions={req.actions} onOpen={onOpen} mine={ownResult} backend={backend} t={t} rt={rt} />
      <AskChoices req={req} state={state} options={options} ask={ask} question={question} onTap={onTap} onSend={onSend}
        onResend={onResend} onDiscard={onDiscard} t={t} formats={formats} />
      <DocumentCards documents={documents} first={firstId ? first : null} backend={backend} onOpen={onOpen} t={t} />
      <SearchProof req={req} chat={chat} backend={backend} />
      {answer.writtenBy === 'work' && ['stopped', 'failed'].includes(answer.kind) && backend && place ? <FoundSoFar quiet backend={backend} chat={place} request={req.id} /> : null}
      {actions && <ActionsShown note={actions} backend={backend} onOpenChat={openItem} t={t} />}
      {line?.listed && !actions && <OpenItemActions line={line} t={t} onOpen={openItem} />}
      <RepeatActions req={req} state={state} me={me} onSend={onSend} t={t} />
      {notSearched ? <Hint data-wrap data-testid="chat2-search-failed">{t('hud.chat2.searchFailed', { why: notSearched })}</Hint> : null}
      <SavedFacts confirmation={chat && confirmationOf(state, req.id, me)} confirm={onSend} notes={answer.notes} backend={backend} chat={chat} rid={req.id} t={t} />
      <GuideActions notes={answer.notes} workspaceRole={workspaceRole} t={t} cloud={cloud ? { ...cloud, rid: req.id } : null} />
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
  if (!answer || answer.kind === 'failed' || !String(answer.text || '').trim()) return null
  return (
    <Cluster data-hud="reply-foot">
      <CopyButton text={answer.text} t={t} />
      {made?.id ? <PictureTools made={made} backend={backend} cid={cid} t={t} /> : !documents.length ? <ShareButton backend={backend} doc={{ title: questionTitle(req.message), text: String(answer.text || '') }} /> : null}
    </Cluster>
  )
}

function Foot({ req, dot, t, state, actionCount, rt, backend, mine }) {
  const limit = ceilingOf(state, req.id)
  const paid = settledWorkCost(req)
  return (
    <>
      {limit > 0 && paid !== null ? <Hint data-testid="chat2-plan-result">{t('hud.chat2.planCard.result', {
        limit: ceilings.ceiling(limit), paid: formatMoneyByKind('cost', paid, 'USD'),
      })}</Hint> : null}
      {dot ? <ReplyDot req={req} rt={rt} backend={backend} mine={mine} /> : null}
      {actionCount ? <Hint data-testid="chat2-actions" data-count={actionCount}>{t('hud.chat2.actions', { count: actionCount })}</Hint> : null}
    </>
  )
}

export function RequestRow({ row, rt, onConnections, checking, checkedHere, onOpen, onWork, t, formats, workspaceRole, backend, cloudKey = false, pictures, instead = null, ready = null }) {
  const { state, out, me, actions: act } = rt
  const req = row.request
  const marks = rt.head?.marks?.filter(m => m.turn_id === req.id) || []
  const erased = marks.find(m => m.kind === 'erased')
  if (erased) return row.late ? null : (
    <Exchange data-testid="chat2-request" data-request-id={req.id} id={`chat2-request-${req.id}`}
      question={<FactMark mark={erased} />} />
  )
  const work = req.workItemId ? state.work[req.workItemId] : null
  const answer = req.answer
  const { view, options, ask, failed, answerStop } = placesOf(state, req, out, me)
  const mine = isMine(req, me)
  const opening = state.opening?.[req.id] || closingOf(answer)
  const documents = answer ? documentsOf(req, answer, state.outputs).filter(([, output]) => !shownLater(output, req.id, state)) : []
  const line = withoutCards(rt.openItems?.[req.id])
  const openItem = (cid, rid) => act.openChat(cid, rid, { cid: rt.cid, rid: req.id })
  const answerPart = row.answerHere && answer ? (
    <Committed line={line} openItem={openItem} me={me} onConnections={onConnections ? () => { pressedInChat(rt.cid, mine ? req.id : null); onConnections() } : null} cloud={mine && cloudKey ? { backend, cid: rt.cid } : null} workspaceRole={workspaceRole} req={req} answer={answer} state={state} options={options} ask={ask} question={questionOf(state, req.id, { me })}
      onOpen={onOpen} onTap={act.tap} onSend={act.send}
      onResend={act.resend} onDiscard={act.discard} onReconnect={act.reconnect} t={t} formats={formats}
      backend={backend} documents={documents} rt={rt} place={rt.cid} chat={mine ? rt.cid : null} ownResult={mine} retry={view !== 'failed' && failed?.buttons.includes('retryRequest') ? () => act.retry(req) : null} />
  ) : null
  if (row.late) {
    // the notice of a late result (owner ruling of 26 Nov): its answer stands under its own question; here only a line
    // that jumps to it
    if (checking) return null
    return (
      <div data-testid="chat2-late-notice" data-request-id={req.id} data-late="true" style={COLUMN}>
        <div className="hud-kit" data-hud="reply-to">
          <Hint>{t('hud.chat2.lateReady')}</Hint>
          <Described testid="chat2-jump-title" t={t} rows={[{
            key: req.id, title: (work && work.title) || String(req.message || '').slice(0, 60),
            button: (title) => <Button variant="ghost" compact data-testid="chat2-jump" data-request-id={req.id}
              aria-description={title} onClick={() => onOpen({ jump: req.id })}>{t('hud.chat2.lateShow')}</Button>,
          }]} />
        </div>
      </div>
    )
  }
  const own = rowLook(req.id, state, out)
  const live = row.live
  const life = row.stateWord
  const active = !!(life.line || life.stopping)
  // the person wrote on while this answer is written: the line above it carries its steps and its Stop, and no word says it
  const behind = runsBehind(rt, req)
  const answerStopButton = !behind && answerStop?.buttons.includes('stop') ? (
    <Button compact variant="ghost" data-testid="chat2-stop" data-stop="answer" disabled={!!answerStop.disabled}
      aria-disabled={answerStop.disabled ? 'true' : undefined} onClick={() => act.stop(req.id)}>{t('hud.chat2.stop')}</Button>
  ) : null
  const made = madePictureOf(answer, view === 'failed' ? null : state.drawing?.[req.id])
  const lastLookup = req.lookups?.at(-1)
  const reading = !behind && !answer && view !== 'failed' && lastLookup?.op === 'reading'
  // a picture being made shows its own quiet field: no line of words beside it
  const tools = !behind && !answer && view !== 'failed' ? (state.doing?.[req.id] || []).filter(tool => !made || tool !== 'create_picture') : []
  const doing = tools.length ? tools : null
  const readLine = reading ? <StatusLine data-testid="chat2-reading">{lookedUpLine(t, lastLookup)}</StatusLine>
    : doing ? <StatusLine data-testid="chat2-doing">{[...new Set(doing.map(tool => t(`hud.chat2.doing.${tool}`, { defaultValue: t('hud.chat2.doing.other') })))].join(' ')}</StatusLine> : null
  const after = waitsForReplyOf(req)
  const waits = !behind && !readLine && !made && !checkedHere && !after && (own ? own.line === 'waitingReply' : view === 'waiting')
  const approvals = openApprovals(state, req.id)
  const source = rt.target?.cid === rt.cid && rt.target.rid === req.id && (rt.target.from ||  approvals.length)
  const permission = actionText('pending', workspaceRole, { mine })
  const { receipts, settled } = actionRowsOf(state, req.id)
  const shownInAnswer = r => answerPart && savedSummary(r) && answer?.text?.includes(r.summary)
  const workLine = active && work ? (
    <StatusLine key="work" pulse={false} data-testid="chat2-prior-work">
      {t('hud.chat2.priorWork')}
    </StatusLine>
  ) : null
  const fallback = workDefaultFallbackOf(req)
  const fallbackModels = fallback && { model: modelName(fallback.model),
    ...(fallback.chosen ? { chosen: modelName(fallback.chosen) } : {}) }
  const answerStopFailure = answerStop?.line === 'stopFailed' ? (
    <Refusal key="asf" value={refusal(t, WORDS.stopFailed)} data-testid="chat2-stop-failed" />
  ) : null
  // it failed for the AI, and another model of theirs can answer: the one press is to go on with that one
  const other = view === 'failed' && ready && AI_FAILS.includes(req.failure?.plain_key) && failed?.buttons.includes('retryRequest') ? ready : null
  const parts = [
    req.ack && !receipts.some(shownInAnswer) ? <div key="ack" data-testid="chat2-ack"><KalmexWords text={req.ack} /></div> : null,
    fallback ? (
      <Hint key="work-default-fallback" data-testid="chat2-work-default-fallback" data-wrap-name="">
        {fallback.chosen
          ? t(workspaceRole === 'owner' ? 'reply.model.defaultFellBackOwner' : 'reply.model.defaultFellBack', fallbackModels)
          : t('reply.model.allowedFallback', fallbackModels)}
      </Hint>
    ) : null,
    made ? <AnswerPicture key="picture" made={made} backend={backend} cid={rt.cid} t={t} /> : null,
    live && !answer && live.part === 'ack' ? (
      // work being set up: a state, not yet the reply (the committed ack takes its place)
      <StatusLine key="live" data-testid="chat2-starting"><Data of="model">{live.text}</Data></StatusLine>
    ) : live && !answer ? (
      <div key="live" data-testid="chat2-answer" data-kind="answer" data-state="streaming">
        <KalmexWords text={live.text} testid="chat2-answer-text" writing />
      </div>
    ) : null,
    answerStopButton ? <div key="answer-stop" data-hud="answer-stop" style={{ display: 'flex', justifyContent: 'flex-end' }}>{answerStopButton}</div> : null,
    answerStopFailure,
    !answer && req.actions?.length ? <ActionCards key="actions" actions={req.actions} onOpen={onOpen} mine={mine} backend={backend} t={t} rt={rt} /> : null,
    answerPart ? <div key="answer">{answerPart}</div> : null,
    active ? workLine : null,
    // the work's own number ("Item n") is never drawn alone: it means something only beside the work-limit question
    life.stopped ? (
      <StatusLine key="stopped" pulse={false} data-testid="chat2-stopped">{t(life.stopped)}</StatusLine>
    ) : null,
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
        <StandingLines approval={state.approvals[receipt.allowed_by?.approval_id]} allowedBy={receipt.allowed_by} t={t} />
      </div>
    )),
    ...settled.map(a => <ApprovalCard key={a.approval_id} approval={a} workspaceRole={workspaceRole} t={t} />),
    work?.reasonCode === 'month_budget' && !answer ? (
      <RepairActions req={req} key="work-reason" answer={{ reason_code: work.reasonCode }} workspaceRole={workspaceRole} t={t} />
    ) : null,
    ...approvals.map(a => <ApprovalCard key={a.approval_id} approval={a} at={permission.approval ? approvalPlace(a.approval_id, state, out) : { buttons: [], other: true }}
      onDecide={act.decide} workspaceRole={workspaceRole} canAlways={permission.always} t={t} />),
    own?.line === 'noReply' || own?.line === 'usageUnavailable' ? (
      <FailedCard key="undelivered" data-testid="chat2-undelivered" data-reason={own.cause}
        words={{ title: t('chat.card.errorTitle'), text: t(WORDS[own.line]) }} chip={t('chat.card.state.failed')}>
        <Cluster data-hud="card-buttons"><ItemButtons item={own.of} buttons={own.buttons} onResend={act.resend} onDiscard={act.discard} t={t} /></Cluster>
      </FailedCard>
    ) : null,
    view === 'failed' ? (
      <Cluster key="failed" data-testid="chat2-failed">
        {answer?.kind !== 'failed' && (other ? t('hud.chat2.failure.anotherReady') : failureKeyOf(req) ? t(failureKeyOf(req)) : t(`hud.chat2.failure.${(req.failure && req.failure.plain_key) || 'failed'}`,
          { defaultValue: t('hud.chat2.failure.failed') }))}
        {failed?.line === 'formFailed' ? <Hint data-testid="chat2-form-failed">{t(WORDS.formFailed)}</Hint> : null}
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
  // gold glass only while an approval or a plan in this exchange waits for a decision (the kit's rule)
  const asking = approvals.length > 0
  const foot = !checking && (dot || receipts.length || settled.length) ? (
    <Foot actionCount={receipts.length + settled.length} req={req} dot={dot} state={state} t={t} rt={rt} backend={backend} mine={mine} />
  ) : null
  const replyTools = !checking && row.answerHere && answer ? (
    <ReplyTools req={req} answer={answer} documents={documents} t={t} backend={backend} made={made} cid={rt.cid} />
  ) : null
  return <ClientScope id={req.id} backend={backend} answer={answer?.text}>
    <ChatExchange mine={mine} kalmex={req.origin === 'schedule'} author={req.authorId} t={t} tools={replyTools} writing={!!live && !answer && !checking}
      data-testid="chat2-request" data-request-id={req.id} data-seq={req.seq} data-state={req.state || 'received'}
      id={`chat2-request-${req.id}`} tabIndex={-1} data-view={view} data-mine={mine} tone={asking ? 'gold' : undefined}
      question={<>
        {!!source && rt.head?.id === rt.cid && rt.head?.title && <Cluster>
          <Hint data-wrap>{t('hud.chat2.openItems.sourceIn')} <bdi data-testid="chat2-open-item-source">{rt.head.title}</bdi></Hint>
          {rt.target.from && <Button compact variant="ghost" data-testid="chat2-return"
            onClick={() => act.openChat(rt.target.from.cid, rt.target.from.rid)}>
            {t('hud.chat2.openItems.back')}</Button>}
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
      {checking ? workLine : null}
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
      {after && !behind && !readLine ? <StatusLine data-testid="chat2-after-reply">{t('hud.chat2.afterReply')}</StatusLine> : null}
    </ChatExchange>
  </ClientScope>
}

/** An item at its own outbox row (its request is not in the stream yet): the person's line with "Sending" (or the
 *  Checking line by the owner's ruling), or the error card with Retry and Remove. */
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
          // the owner's Checking ruling: a message of this composer says nothing for 1,200 ms, then Checking (with Remove)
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
