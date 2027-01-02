// The two views of the same action.changed snapshots. Only UI choices and
// briefly visible ids live here. No click turns a waiting action into a result.
import './requests.css'
import { useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { Button, Data, Hint, Icon, IconButton } from '@kalmex/ui/react'
import { useOverlayFocus } from '../../lib/kit.js'
import { canManage } from '../../components/account/roles.js'
import { FlowLine, FlowSheet, FlowUnderOrb } from '../flow/FlowPlaces.jsx'
import { useOtherWaiting } from '../work/waiting.js'
import { RequestContext, useSideRoom } from './RequestContext.js'
import { isMine } from './requestState.js'
import { runningOf, RunningCount, RunningProvider } from './Running.jsx'
import { useActionPosts } from './useActionPosts.js'
import { useCardPlaces } from './useCardPlaces.js'
import { CardStrings } from './CardStrings.jsx'
import { aboutOf, Address, Detail, Mark, Part, shortState } from './rows/ActionCards.jsx'
import { letterOf, MailReader, mailOf } from './MailReader.jsx'
import { ClientScope, useClient, useSuggestion } from './ClientName.jsx'
import { filled } from './clientText.js'
import { cardOf, notesOf, useStored, writingOf } from './rows/DraftCard.jsx'
import { onceHere } from './openTabs.js'
import { useKept } from './chatKeep.js'

export function RequestProvider({ rt, backend, phone, inputRef, children }) {
  const room = useSideRoom()
  const narrow = phone || !room
  const items = runningOf(rt)
  const [view, setView] = useState({})
  // the drafts put away with "Not now"; one that is opened again has its card again
  const [away, setAway] = useKept('drafts:away', [])
  const show = (ids, quiet = false) => setView({ cid: rt.cid, ids, quiet, sheet: narrow })
  const read = mail => setView({ cid: rt.cid, mail })
  const close = useCallback(() => setView({}), [setView])
  const current = view.cid === rt.cid ? view : {}
  const putAway = useCallback(id => { if (id) setAway(ids => [...ids.filter(other => other !== id), id]) }, [setAway])
  const opened = current.mail?.draft
  useEffect(() => { if (opened) setAway(ids => ids.includes(opened) ? ids.filter(id => id !== opened) : ids) }, [opened, setAway])
  return <RequestContext.Provider value={{ ...current, narrow, show, read, close, items, inputRef, away, putAway }}>
    <RunningProvider items={items} rt={rt} backend={backend}>{children}</RunningProvider>
  </RequestContext.Provider>
}

function Sheet({ children, title, close }) {
  const ref = useRef(null)
  useOverlayFocus(ref)
  return createPortal(<div ref={ref} className="cb-shade" onPointerDown={e => { if (e.target === e.currentTarget) close() }}
    onKeyDown={e => {
      if (e.key === 'Escape' && !e.defaultPrevented && !document.querySelector('[data-k-pop]')) {
        e.preventDefault()
        e.stopPropagation()
        close()
      }
    }}>
    <section className="cb cb-sheet" role="dialog" aria-modal="true" aria-label={title}>
      <span className="cb-grip" aria-hidden="true" />{children}
    </section>
  </div>, document.body)
}

// Preserve the position of a newly decided row for a moment. On a replay
// nothing was previously waiting on this screen, so old results stay folded.
function useRecent(waiting) {
  const ids = JSON.stringify(waiting.map(a => a.action_id))
  const [previous, setPrevious] = useState(ids)
  const [recent, setRecent] = useState([])
  if (previous !== ids) {
    const now = JSON.parse(ids)
    const gone = JSON.parse(previous).filter(id => !now.includes(id))
    setPrevious(ids)
    if (gone.length) setRecent(gone)
  }
  useEffect(() => {
    if (!recent.length) return
    const timer = setTimeout(() => setRecent([]), 2100)
    return () => clearTimeout(timer)
  }, [recent])
  return recent
}

function valueOf(action, ...keys) {
  return action.fields.find(f => keys.includes(f.key))?.value
}

/** A mail beside the chat, written or waiting to go out, each the same small card (always a card, without the draft's internal
 *  context, with an edit option that opens it in the chat): what it is, whom it goes to, Edit. It is read, changed and sent only where the whole of it stands. */
function MailCard({ id, message, subject, to, look = 'waiting', status, first, disabled, busy, failed, onEdit, onAway, none }) {
  const { mail, ids } = useContext(RequestContext)
  const { t } = useTranslation()
  const reading = mail && (mail.id === id || mail.draft === id)
  const waiting = look === 'waiting'
  const kind = t(waiting || look === 'rejected' ? 'hud.chat2.requests.draft' : 'hud.chat2.requests.letter')
  return <li><div className="k-glass k-exchange-card cb-card" data-testid="chat2-mail-card" role="group" aria-label={kind + ': ' + subject} data-action-id={id} data-message={message}
    data-state={look} data-lit={reading || (waiting && ids?.includes(id)) || undefined}>
    <div className="cb-card__top">
      <span className="cb-card__icon"><Icon name={waiting ? 'mail' : look === 'done' ? 'check' : 'close'} /></span>
      <span className="cb-card__words">
        <b><i><Data of="business">{kind}</Data></i><Data of="business">{subject}</Data></b>
        {!waiting ? <span role="status">{status}</span> : reading ? <span>{t('hud.chat2.requests.reading')}</span>
          : <span><Data of="business"><Address>{to || t('hud.chat2.client.chooseMail')}</Address></Data></span>}
      </span>
      {waiting && !reading && (busy || failed) && <div className="cb-feedback">
        <Hint role={busy ? 'status' : 'alert'} data-wrap>{t(busy ? 'hud.chat2.many.updating' : 'hud.chat2.many.error')}</Hint>
      </div>}
    </div>
    {waiting && !reading && <div className="cb-card__do">
      <Button compact variant="main" data-first={first || undefined} data-cb-open="" disabled={disabled} onClick={onEdit}>{t('hud.chat2.requests.edit')}</Button>
      <Button compact variant="ghost" disabled={disabled} onClick={onAway}>{t('hud.chat2.requests.away')}</Button>
      {none}
    </div>}
  </div></li>
}

/** The card of a mail that waits for the yes, or was just decided. */
function MailRequest({ action, message, first, posts, editing, none, t }) {
  const { read, putAway } = useContext(RequestContext)
  const letter = letterOf(action.fields, action.outside)
  const pending = posts.pending(action)
  return <MailCard id={action.action_id} message={message} subject={letter.subject || String(action.title)} to={letter.to} look={action.state} status={shortState(t, action)} first={first}
    disabled={pending || editing} busy={pending} failed={posts.error(action)} onEdit={() => read({ id: action.action_id })}
    onAway={() => { putAway(action.draft); posts.post(action, 'decide', { decision: 'reject' }) }} none={none} />
}

/** A waiting card of everything else. */
function Request({ action, message, first, always, posts, onEdit, editing, t, bulk }) {
  const { ids } = useContext(RequestContext)
  const { action_id: id, state, tool, title, fields } = action
  const [open, setOpen] = useState(!!action.outside.length || !!valueOf(action, 'earlier'))          // what somebody else wrote is seen whole before the yes, and that it may be there already
  const [kept, setKept] = useState(null)
  const waiting = state === 'waiting'
  const pending = posts.pending(action)
  const decide = decision => posts.post(action, 'decide', { decision })
  const allow = async () => setKept((await posts.post(action, 'decide', { decision: 'approve', always: true }))?.always_saved ?? null)
  const about = aboutOf(action)
  const what = String(about || title)
  const kind = !about ? null : tool === 'create_task' ? t('hud.chat2.requests.task') : title
  const short = valueOf(action, 'due', 'when', 'cost', 'to', 'status', 'email', 'instead')
  const icon = tool === 'add_calendar_block' ? 'clock' : 'tasks'
  // what stands at the top of the card is not said again under it, and a card with nothing more has nothing to open
  const details = fields.filter(f => f.choices?.length || f.free || f.value !== about && f.value !== short)
  const inside = !!(details.length || action.always || bulk)
  const more = inside && !!(open || editing)
  return <li><div className="k-glass k-exchange-card cb-card" data-testid="chat2-action" role="group" aria-label={title} data-action-id={id} data-message={message}
    data-state={state} data-lit={waiting && (ids?.includes(id) || more) || undefined}>
    <div className="cb-card__top">
      <span className="cb-card__icon"><Icon name={waiting ? icon : state === 'done' ? 'check' : 'close'} /></span>
      <span className="cb-card__words">
        <b>{kind && <i><Data of="business">{kind}</Data></i>}<Data of="business">{what}</Data></b>
        {!waiting ? <span role="status">{shortState(t, action)}</span>
          : short ? <span><Data of="business"><Address>{short}</Address></Data></span> : null}
        {/* a source is named when it is somebody else's; that Kalmex took it from this very chat needs no line here (the opened mail names all) */}
        {waiting && action.outside.filter(source => !action.from_here?.includes(source)).map((source, i) =>
          <Hint key={i} data-wrap><Address>{t('hud.chat2.many.page', { source })}</Address></Hint>)}
        {kept !== null && state === 'done' && <Hint role="status" data-wrap>{t(kept ? 'hud.chat2.many.alwaysOn' : 'hud.chat2.many.alwaysFailed')}</Hint>}
      </span>
      {waiting && inside && <Button variant="link" data-cb-more="" aria-expanded={more} disabled={editing}
        aria-label={t('hud.chat2.many.details') + ': ' + what} onClick={() => setOpen(!open)}><Icon name="down" /></Button>}
      {waiting && more && <div className="cb-details">
        {details.map(field => field.choices?.length || field.free
          ? <Part key={field.key} field={field} disabled={pending || editing} t={t} onEdit={on => onEdit(on ? id : null)}
            change={value => posts.post(action, 'change', { key: field.key, value })} />
          : <Detail key={field.key} field={field} t={t} />)}
        {action.always && <div className="cb-origin"><Hint>{t('hud.chat2.requests.from')}</Hint>{t('hud.chat2.requests.own')}</div>}
        {always && <>
          <Button variant="link" disabled={pending || editing} data-testid="chat2-always" onClick={allow}>{t('hud.chat2.many.always')}</Button>
          <Hint data-wrap>{t('hud.chat2.many.alwaysCovers')}</Hint>
        </>}
        {bulk}
      </div>}
      {waiting && (posts.error(action) || pending) && <div className="cb-feedback">
        <Hint role={pending ? 'status' : 'alert'} data-wrap>{t(pending ? 'hud.chat2.many.updating' : 'hud.chat2.many.error')}</Hint>
      </div>}
    </div>
    {waiting && <div className="cb-card__do">
      <Button compact variant="main" data-first={first || undefined} disabled={pending || editing} onClick={() => decide('approve')}>{t('hud.chat2.many.approve')}</Button>
      <Button compact variant="ghost" disabled={pending} onClick={() => decide('reject')}>{t('hud.chat2.many.reject')}</Button>
    </div>}
  </div></li>
}

/** The mails written in this chat that nobody saved, sent or put away yet, the newest of each draft: [{ req, note }], oldest first. */
export function openDrafts(requests, all, away) {
  const written = notesOf(requests)
  const newest = written.filter(({ note }, i) => !written.slice(i + 1).some(later => later.note.draft_id === note.draft_id))
  return newest.filter(({ note }) => !away.includes(note.draft_id) && !cardOf(all, note.draft_id))
}

/** What the person's last message made of a mail that was there before it: written anew, or asked to be sent. It opens in the chat by itself, once,
 *  so that after an update the old draft closes and the new one opens.*/
export function changedMail(requests) {
  const last = requests.at(-1), before = requests.slice(0, -1)
  const known = [...notesOf(before).map(w => w.note.draft_id), ...before.flatMap(r => (r.actions || []).map(a => a.draft))].filter(Boolean)
  const asked = (last?.actions || []).findLast(a => mailOf(a) && a.state === 'waiting' && known.includes(a.draft))
  const note = last && notesOf([last]).findLast(w => known.includes(w.note.draft_id))?.note
  return asked ? { id: last.id, mail: { id: asked.action_id } } : note ? { id: last.id, mail: { draft: note.draft_id, rid: last.id } } : null
}

/** The card of a written mail that nobody asked to send yet. */
function Draft({ req, written, cid, backend, onAway }) {
  const { read } = useContext(RequestContext)
  const [now] = useStored(written.draft_id, req.id, cid, backend, true)
  const note = now ? { ...written, ...now, new_to: now.to === [written.to].flat().join(', ') ? written.new_to : '' } : written
  const { client } = useClient()
  const to = [note.to].flat().join(', ')
  useSuggestion({ to, from: note.from, words: req.message + '\n' + note.text.trim().split('\n')[0], unsure: !!note.new_to, wanted: !to || !!note.new_to })
  return <MailCard id={note.draft_id} message={req.id} subject={filled(note.subject, client)} to={client?.email ?? to} onEdit={() => read({ draft: note.draft_id, rid: req.id })} onAway={onAway} />
}

// A bulk press retains the original per-answer scope and tool eligibility.
// Mixed groups spell out precisely which cards their yes will cover.
function Bulk({ group, posts, editing, t, header = false }) {
  const waiting = group.filter(a => posts.waiting.includes(a))
  const eligible = waiting.filter(a => posts.eligible.includes(a))
  if (waiting.length < 2) return null
  const label = t('hud.chat2.many.all', { count: eligible.length })
  const list = t('hud.chat2.many.includes') + ' ' + eligible.map(a => a.title + (aboutOf(a) ? ': ' + aboutOf(a) : '')).join('; ')
  const approve = eligible.length > 1 && <Button variant="link" disabled={!!editing || eligible.some(posts.pending)}
    aria-label={label} title={list} onClick={() => eligible.forEach(a => posts.post(a, 'decide', { decision: 'approve' }))}>
    {header && eligible.length === waiting.length ? t('hud.chat2.requests.all') : label}
  </Button>
  if (header) return approve
  return <div className="cb-bulk">
    {approve && <><Hint data-wrap><Data of="business">{list}</Data></Hint>{approve}</>}
    <Button variant="link" disabled={waiting.some(posts.pending)}
      onClick={() => waiting.forEach(a => posts.post(a, 'decide', { decision: 'reject' }))}>
      {t('hud.chat2.many.none', { count: waiting.length })}
    </Button>
  </div>
}

function useCardFocus(waiting, visible) {
  const { ids, quiet, inputRef, narrow, sheet } = useContext(RequestContext)
  const focused = useRef(null)
  const signature = waiting.map(a => a.action_id).join()
  useLayoutEffect(() => {
    if (!visible || !ids?.length || typeof document === 'undefined') return
    const target = [...document.querySelectorAll('.cb-card')].find(el => ids.includes(el.dataset.actionId))
    if (!target) return
    target.scrollIntoView({ block: 'nearest' })
    if (!quiet) target.querySelector('button:not(:disabled)')?.focus({ preventScroll: true })
  }, [ids, quiet, visible])
  useLayoutEffect(() => {
    if (!focused.current || typeof document === 'undefined') return
    const previous = focused.current
    if (previous.isConnected && !previous.disabled) return
    focused.current = null
    if (document.activeElement !== document.body && !document.activeElement?.disabled) return
    const next = document.querySelector('.cb-card[data-state="waiting"] button:not(:disabled)')
    const fallback = narrow && document.querySelector(sheet && visible ? '.cb-sheet button:not(:disabled)' : '[data-cb-bar]')
    ;(next || fallback || inputRef.current)?.focus()
  }, [signature, visible, narrow, sheet, inputRef])
  return e => { focused.current = e.target }
}

/** Beside the chat, at its start: the cards at their messages (useCardPlaces.js). */
function Beside({ label, parts, children }) {
  return <section ref={useCardPlaces(parts)} className="cb cb-block" aria-label={label}>{children}</section>
}

export function RequestPanel({ rt, backend, t, workspaceRole, onWork, flowOn, onFlowClose, phone }) {
  const { narrow, items, mail, show, read, sheet, close, away, putAway } = useContext(RequestContext)
  const other = useOtherWaiting(rt.cid)
  const requests = rt.rows.filter(({ late, request }) => !late && isMine(request, rt.me) &&
    !rt.head?.marks?.some(m => m.kind === 'erased' && m.turn_id === request.id)).map(row => row.request)
  const groups = rt.readOnly || rt.gone ? [] : requests.filter(r => r.actions?.length)
  const actions = groups.flatMap(r => r.actions)
  const posts = useActionPosts(actions, !rt.readOnly && !rt.gone, backend)
  const { waiting } = posts
  const changed = rt.readOnly || rt.gone ? null : changedMail(requests)
  useEffect(() => { if (changed) onceHere(changed.id, 'mail:' + changed.id, () => read(changed.mail)) }, [changed?.id]) // eslint-disable-line react-hooks/exhaustive-deps -- once for each message
  const [editId, setEditing] = useState(null)
  const editing = waiting.find(a => a.action_id === editId)
  useEffect(() => { if (narrow && !sheet) setEditing(null) }, [narrow, sheet])
  const recent = useRecent(waiting)
  const cards = actions.filter(a => waiting.includes(a) || recent.includes(a.action_id) || a.action_id === mail?.id)          // what is open in the chat has its card
  const drafts = rt.readOnly || rt.gone ? [] : openDrafts(requests, rt.state.requests, away)
  const active = cards.length > 0 || drafts.length > 0
  const visible = active && (!narrow || sheet)
  const remember = useCardFocus(waiting, visible)
  const batches = groups.filter(r => r.actions.some(a => waiting.includes(a)))
  const title = t('hud.chat2.requests.title')
  const count = waiting.length
  const label = count ? t('hud.chat2.many.count.waiting', { count }) : title
  const bulk = { posts, editing, t }
  const all = batches.length === 1 && batches[0].actions.filter(a => posts.eligible.includes(a)).length > 1
    && <Bulk {...bulk} group={batches[0].actions} header />
  const elsewhere = other > 0 && onWork && <Button variant="link" data-cb-other="" onClick={() => { close(); onWork() }}>
    {t('hud.chat2.requests.other', { count: other })}</Button>
  const foot = narrow ? elsewhere : (all || elsewhere) && <div className="cb-foot">{all}{elsewhere}</div>
  const parts = JSON.stringify([cards.map(a => [a.action_id, a.state, a.seen, mail?.id === a.action_id]), drafts.map(d => [d.note.draft_id, d.req.id, d.note.subject, mail?.draft === d.note.draft_id]),
    !!all, !!elsewhere])
  const draftsOf = req => drafts.filter(d => d.req === req).map(({ note }) => <ClientScope key={note.draft_id} id={writingOf(note.draft_id, req.id)} draft={note.draft_id} backend={backend}><Draft req={req} written={note} cid={rt.cid} backend={backend} onAway={() => putAway(note.draft_id)} /></ClientScope>)
  const inOrder = requests.filter(r => groups.includes(r) || drafts.some(d => d.req === r))
  const rows = visible && inOrder.map(req => {
    if (!req.actions?.length) return draftsOf(req)
    const group = req.actions.filter(a => cards.includes(a))
    const primary = canManage(workspaceRole) && group.find(a => a.always && waiting.includes(a))
    // a group of only mail has no details in its cards to hold its Reject all: it stands in the last of them
    const pending = group.filter(a => waiting.includes(a))
    const none = pending.length > 1 && pending.every(mailOf) && pending.at(-1)
    return [...draftsOf(req), ...group.map(action => {
      const own = { action, message: req.id, posts, t, first: action === waiting[0] && !mail, editing: action === editing }
      return mailOf(action) ? <MailRequest key={action.action_id} {...own} none={action === none && <Bulk {...bulk} group={pending} />} />
        : <Request key={action.action_id} {...own} always={action === primary} onEdit={setEditing} bulk={pending.length > 1 && <Bulk {...bulk} group={group} />} />
    })]
  })
  const content = visible && <div className="cb-content" onFocusCapture={remember}>
    {narrow && <header className="cb-head">
      <h2>{label}</h2>
      {all}
      <IconButton icon="close" label={t('kit.window.close')} onClick={close} data-focus-first="" />
    </header>}
    <ol className="cb-cards">{rows}</ol>
    {foot}
    {narrow && flowOn && <FlowLine rt={rt} backend={backend} />}
  </div>
  useEffect(() => {
    if (!active && sheet) close()
  }, [active, sheet, close])
  return <>
    {flowOn && rt.cid && (!narrow ? <FlowUnderOrb rt={rt} backend={backend} />
      : !active && !mail && <FlowSheet rt={rt} backend={backend} onClose={onFlowClose} phone={phone} />)}
    {active && !narrow && <Beside label={label} parts={parts}>{content}</Beside>}
    {active && !narrow && <CardStrings parts={parts} />}
    {active && narrow && !mail && <Button variant="link" data-cb-bar="" onFocus={remember} aria-expanded={!!sheet} onClick={() => show([])}>
      {count > 0 && <><Mark look="waiting" /><b>{label}</b></>}
      {!count && <b>{cards.length ? shortState(t, cards[0]) : t('hud.chat2.requests.draft')}</b>}
      <RunningCount items={items} t={t} />
      <span className="cb-turn cb-turn--up"><Icon name="down" /></span>
    </Button>}
    {visible && narrow && <Sheet title={title} close={close}>{content}</Sheet>}
    {mail && <MailReader rt={rt} selection={mail} backend={backend} posts={posts} role={workspaceRole} t={t} />}
  </>
}
