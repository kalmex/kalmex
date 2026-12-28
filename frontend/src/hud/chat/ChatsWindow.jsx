// The person's chats inside the chat: S13's history list (GET /history/threads, through the one chat
// screen's chats client, hud/chat2/chatsClient.js) as a kit window
// in the HUD's window column and over the phone chat. My chats and the ones shared with the business, most
// recent first. Built on the kit's parts by the owner's rules (packages/kalmex-ui/README.md): a Window with its
// X (onClose), a Menu with one row per chat (its time, or "Open now" / "Shared" as the row's note) and a first
// row that starts a new chat. A shared chat of another person opens read only. The kit's screen guard checks
// this file. It stays current by itself: a chat started, renamed, shared or written in on another
// device or tab reads the list again (useLive, `chats.chats`), quietly: the rows shown stay until the new ones come.
// A chat of my own can be renamed and moved to the trash (feature 3.1, chat trash), and the trash restores a chat or
// deletes it for good, through the same chats client (S14 - CHAT-TRASH-LAND: on the one chat screen).
import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { refusal, refusalOf } from '../../shell/backend/refusal.js'
import { Refusal } from '../../shell/ui/refusal.jsx'
import { canRetryRead } from '../../shell/backend/readJson.js'
import { useReadSignal } from '../../shell/backend/useReadSignal.js'
import { Button, Data, Field, Hint, IconButton, Menu, MenuItem, Note, Window } from '../../lib/kit.js'
import { ChatTitle } from '../../components/history/ChatTitle.jsx'
import { formatRecent } from '../../lib/format.js'
import { neverUsed, titleOf } from '../../lib/historyThread.js'
import { OUTBOX_PREFIX, OLD_OUTBOX_PREFIX } from '../../lib/keptOutbox.js'
import { useLive } from '../../live/useLive.js'
import { usePlaces } from '../../shell/places/Places.jsx'
import './chat.css'

const LONG_PRESS = 500        // ms a finger rests on a row before its whole title shows

export function ChatsWindow({ chats, current, onOpen, onNew, onTrashedCurrent }) {
  const { t, i18n } = useTranslation()
  const { place, open, onBack, onClose } = usePlaces()
  const trashOpen = place?.name === 'chats:trash'
  const reads = useReadSignal(!trashOpen)
  const [trashError, setTrashError] = useState(null)
  const [trashRead, setTrashRead] = useState(0)
  const [trashed, setTrashed] = useState(null)
  const [confirming, setConfirming] = useState(null)
  const [undo, setUndo] = useState(null)
  const [notice, setNotice] = useState('')
  const trashButton = useRef(null)
  const trashFocus = useRef(null)
  const trashPanel = useRef(null)

  useEffect(() => {
    if (!undo) return
    const timer = setTimeout(() => setUndo(null), 6000)
    return () => clearTimeout(timer)
  }, [undo])

  useLayoutEffect(() => {
    if (trashOpen) (trashFocus.current || trashPanel.current?.querySelector('[data-k-back]'))?.focus()
  }, [trashOpen, confirming, trashed])
  const [state, setState] = useState({ threads: [], next: null, loading: true, error: false })
  const load = useCallback(async (offset = 0) => {
    const signal = reads.current
    if (signal.aborted) return
    setState(s => ({ ...s, loading: true, error: false }))
    try {
      const page = await chats.threads({ scope: 'all', offset }, signal)
      if (signal.aborted) return
      setState(s => ({ threads: offset ? [...s.threads, ...page.threads.filter(x => !s.threads.some(y => y.id === x.id))] : page.threads,
        next: page.next_offset, loading: false, error: false }))
    } catch (error) {
      if (!signal.aborted) setState(s => ({ ...s, loading: false, error: { cause: error, offset } }))
    }
  }, [chats])
  useEffect(() => { if (!trashOpen && state.loading) load(state.next ?? 0) }, [load, trashOpen])
  // something changed in a chat: the pages shown are read again (as many rows as are shown, at least one page)
  const shown = useRef(0)
  shown.current = state.threads.length
  const pendingRefresh = useRef(false)
  const reread = useCallback(async () => {
    const signal = reads.current
    pendingRefresh.current = true
    if (signal.aborted) return
    try {
      let threads = [], offset = 0, next = null
      do {
        const page = await chats.threads({ scope: 'all', offset }, signal)
        if (signal.aborted) return
        threads = [...threads, ...page.threads.filter(x => !threads.some(y => y.id === x.id))]
        next = page.next_offset
        offset = next
      } while (next != null && threads.length < shown.current)
      setState(s => ({ ...s, threads, next, error: false }))
    } catch { /* the list shown stays; the next change reads again */ }
    finally { if (!signal.aborted) pendingRefresh.current = false }
  }, [chats])
  useLive(['chats.chats', 'chats.requests'], reread)       // the chat itself, and a new message in it: it moves up
  useEffect(() => {
    if (!trashOpen && pendingRefresh.current && !state.loading) reread()
  }, [trashOpen, reread])
  // a long title shows two lines, then "..."; the whole title shows while its row has the focus (keyboard) or
  // after a long press (touch), never only on hover
  const [actions, setActions] = useState(null)
  const [editing, setEditing] = useState(null)
  const [draft, setDraft] = useState('')
  const [problem, setProblem] = useState('')
  const [saving, setSaving] = useState(false)
  const moreButtons = useRef(new Map())
  const renameAction = useRef(null)
  const restoreFocus = useRef(null)
  useLayoutEffect(() => {
    if (actions || saving || !restoreFocus.current) return
    moreButtons.current.get(restoreFocus.current)?.focus()
    restoreFocus.current = null
  }, [actions, saving])
  useEffect(() => {
    if (actions && !editing) renameAction.current?.focus()
  }, [actions, editing])

  function closeActions(id) {
    setActions(null)
    setEditing(null)
    setProblem('')
    restoreFocus.current = id
  }

  async function saveTitle(event, id) {
    event.preventDefault()
    if (saving) return
    if (!draft.trim()) {
      setProblem(refusal(t, 'hud.chatName.empty'))
      return
    }
    setSaving(true)
    setProblem('')
    const result = await chats.name(id, draft)
    setSaving(false)
    if (!result.ok) {
      setProblem(refusalOf(t, { code: result.error }, 'hud.chatName.failed', { codes: { not_yours: 'hud.chatName.notYours' } }))
      return
    }
    setState(previous => ({
      ...previous,
      threads: previous.threads.map(thread => thread.id === id
        ? { ...thread, title: result.title, title_custom: true }
        : thread),
    }))
    closeActions(id)
  }

  function readTrash() {
    setNotice('')
    setTrashed(null)
    setTrashError(null)
    setTrashRead(n => n + 1)
  }
  useEffect(() => { setConfirming(null); setNotice(''); setTrashed(null); setTrashError(null) }, [trashOpen])
  useEffect(() => {
    if (!trashOpen) return
    const controller = new AbortController()
    const { signal } = controller
    chats.trashedChats(signal).then(rows => {
      if (!signal.aborted) setTrashed(rows)
    }).catch(error => {
      if (!signal.aborted) setTrashError({ cause: error })
    })
    return () => controller.abort()
  }, [chats, trashOpen, trashRead])

  function failure(error, back, retry) {
    return <Refusal value={refusalOf(t, error.cause, 'chat.chats.failed')} look="chip">
      <Button variant="ghost" onClick={back}>{t('history.back')}</Button>
      {canRetryRead(error.cause) && <Button variant="ghost" onClick={retry}>{t('history.tryAgain')}</Button>}
    </Refusal>
  }

  async function changeTrash(operation, id) {
    if (saving) return
    setSaving(true)
    setNotice('')
    const result = await chats.chatAction(operation, id)
    setSaving(false)
    if (!result.ok) {
      setNotice(result.error === 'active_schedule' ? t('chat.chats.trashSchedule')
        : result.error === 'busy' ? t('chat.chats.trashBusy') : t('chat.chats.trashFailed'))
      return
    }
    if (operation === 'trash') {
      setState(previous => ({ ...previous, threads: previous.threads.filter(chat => chat.id !== id) }))
      closeActions(id)
      setUndo(id)
      try {
        localStorage.removeItem(OUTBOX_PREFIX + id)
        localStorage.removeItem(OLD_OUTBOX_PREFIX + id)
        if (current === id) localStorage.removeItem(OLD_OUTBOX_PREFIX + 'default')
      } catch { /* storage can be disabled */ }
      if (current === id) onTrashedCurrent?.()
      trashButton.current?.focus()
    } else {
      setConfirming(null)
      setTrashed(previous => previous?.filter(chat => chat.id !== id) ?? null)
      setUndo(null)
      if (operation === 'restore') {
        if (trashOpen) setState(s => ({ ...s, loading: true, next: 0 }))
        else load(0)
      }
      if (!trashOpen) trashButton.current?.focus()
    }
    setNotice({ trash: t('chat.chats.trashed'), restore: t('chat.chats.restored'), erase: t('chat.chats.erased') }[operation])
  }

  function escapeActions(event, id) {
    if (event.key !== 'Escape') return
    event.preventDefault()
    event.stopPropagation()
    if (!saving) closeActions(id)
  }

  const [whole, setWhole] = useState(null)
  const press = useRef({ timer: 0, shown: false })
  useEffect(() => {
    const stop = () => clearTimeout(press.current.timer)
    window.addEventListener('pointerup', stop)
    window.addEventListener('pointercancel', stop)
    return () => { stop(); window.removeEventListener('pointerup', stop); window.removeEventListener('pointercancel', stop) }
  }, [])
  const rowProps = (th) => ({
    'data-whole': whole === th.id ? 'true' : undefined,
    onFocus: () => setWhole(th.id),
    onBlur: () => setWhole(w => (w === th.id ? null : w)),
    onPointerDown: (e) => {
      if (e.pointerType === 'mouse') return
      press.current.shown = false
      clearTimeout(press.current.timer)
      press.current.timer = setTimeout(() => { press.current.shown = true; setWhole(th.id) }, LONG_PRESS)
    },
  })
  // the click that ends a long press only shows the title; the next tap opens the chat
  const opens = (fn) => () => { if (press.current.shown) { press.current.shown = false; return } fn() }
  const title = (th) => th.title_custom ? th.title : titleOf(th.title, i18n.language)
  const listed = state.threads.filter(th => th.id === current || !neverUsed(th))
  const note = (th) => (th.id === current ? t('chat.chats.open')
    : th.shared ? (th.mine ? t('chat.chats.sharedByMe') : t('chat.chats.shared'))
      : <Data of="business">{formatRecent(th.last_message_at)}</Data>)
  if (trashOpen) {
    // a question about one chat goes back to the list of the trash first
    const back = confirming ? () => setConfirming(null) : onBack
    return <div data-hud="chats-window" ref={trashPanel}>
      <Window id="chat-trash" title={t('chat.chats.trash')} onBack={back} onClose={onClose}
        onKeyDown={event => {
          if (event.key !== 'Escape' || saving) return
          event.preventDefault()
          event.stopPropagation()
          if (back) back()
          else onClose()
        }}>
        {confirming ? <>
          <Note>{t('chat.chats.eraseQuestion', { title: confirming.title })}</Note>
          <Menu label={t('chat.chats.trash')}>
            <MenuItem ref={trashFocus} disabled={saving} onClick={back}>{t('chat.chats.cancel')}</MenuItem>
            <MenuItem disabled={saving} onClick={() => changeTrash('erase', confirming.id)}>{t('chat.chats.erase')}</MenuItem>
          </Menu>
        </> : <>
          {trashError ? failure(trashError, back || onClose, readTrash) : null}
          {trashed === null && !trashError && !notice ? <Hint role="status">{t('chat.chats.loading')}</Hint> : null}
          {trashed?.length === 0 ? <Note>{t('chat.chats.trashEmpty')}</Note> : null}
          <Menu label={t('chat.chats.trash')}>
            {trashed?.map((chat, index) => <Fragment key={chat.id}>
              <li><Note><ChatTitle title={chat.title} custom /> {t('chat.chats.trashDays', { count: chat.days_left })}</Note></li>
              <MenuItem ref={index === 0 ? trashFocus : undefined} disabled={saving}
                onClick={() => changeTrash('restore', chat.id)}>{t('chat.chats.restore')}</MenuItem>
              <MenuItem disabled={saving} onClick={() => setConfirming(chat)}>{t('chat.chats.erase')}</MenuItem>
            </Fragment>)}
          </Menu>
        </>}
        {notice ? <Hint role="status">{notice}</Hint> : null}
      </Window>
    </div>
  }
  return (
    <div data-hud="chats-window">
      <Window id="chats" title={t('chat.chats.title')} onBack={onBack} onClose={onClose}>
        <Menu label={t('chat.chats.title')} onKeyDown={event => {
          if (event.defaultPrevented || !['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
          const rows = Array.from(event.currentTarget.querySelectorAll(
            ':scope > li > button.k-menu__item, :scope > li > [data-chat-row] > [data-thread]',
          ))
          const index = rows.indexOf(document.activeElement)
          if (index < 0) return
          event.preventDefault()
          const next = event.key === 'Home' ? 0 : event.key === 'End' ? rows.length - 1
            : (index + (event.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length
          rows[next]?.focus()
        }}>
          <MenuItem icon="plus" onClick={onNew} data-testid="chats-new">{t('chat.chats.new')}</MenuItem>
          {listed.map(th => (
            <li key={th.id} data-chat-item="" onKeyDown={event => {
              if (actions === th.id || editing === th.id) escapeActions(event, th.id)
            }}>
              <div data-chat-row="">
                {editing === th.id
                  ? <form onSubmit={event => saveTitle(event, th.id)}>
                      <Field label={t('hud.chatName.label')} value={draft} onChange={event => setDraft(event.target.value)}
                        autoFocus onFocus={event => event.target.select()} autoComplete="off" maxLength={120} readOnly={saving} />
                      <Refusal value={problem} look="chip" />
                    </form>
                  : <MenuItem bare icon="chat" data-thread={th.id} pressed={th.id === current}
                      note={note(th)} {...rowProps(th)}
                      onClick={opens(th.id === current ? onClose : () => onOpen(th.id))}
                      aria-label={th.id === current ? undefined : t('chat.chats.openOne', { title: title(th) })}>
                      <bdi dir="auto" data-title=""><ChatTitle title={th.title} custom={th.title_custom} lang={i18n.language} /></bdi>
                    </MenuItem>}
                {th.mine ? <IconButton icon="more" label={t('chat.chats.actions', { title: title(th) })}
                  aria-expanded={actions === th.id} disabled={saving}
                  ref={node => {
                    if (node) moreButtons.current.set(th.id, node)
                    else moreButtons.current.delete(th.id)
                  }}
                  onClick={() => {
                    if (actions === th.id || editing) closeActions(th.id)
                    else setActions(th.id)
                  }} /> : null}
              </div>
              {actions === th.id && editing !== th.id
                ? <>
                  <MenuItem bare ref={renameAction} disabled={saving} onClick={() => {
                    setDraft(title(th))
                    setEditing(th.id)
                  }}>{t('chat.chats.rename')}</MenuItem>
                  <MenuItem bare disabled={saving} onClick={() => changeTrash('trash', th.id)}>
                    {t('chat.chats.delete')}
                  </MenuItem>
                </>
                : null}
            </li>
          ))}
          {!state.loading && !state.error && state.next != null
            ? <MenuItem icon="down" onClick={() => load(state.next)}>{t('chat.chats.more')}</MenuItem> : null}
          {undo ? <MenuItem disabled={saving} onClick={() => changeTrash('restore', undo)}>{t('chat.chats.undo')}</MenuItem> : null}
          <MenuItem ref={trashButton} onClick={() => open('chats:trash')}>{t('chat.chats.trash')}</MenuItem>
        </Menu>
        {notice ? <Hint role="status">{notice}</Hint> : null}
        {state.error ? failure(state.error, onClose, () => load(state.error.offset)) : null}
        {!state.loading && !state.error && !listed.length ? <Note>{t('chat.chats.empty')}</Note> : null}
        {state.loading ? <Hint role="status">{t('chat.chats.loading')}</Hint> : null}
      </Window>
    </div>
  )
}
