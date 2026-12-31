// What a pressed number opens, in the place under the numbers: the mails that wait for an answer, or the day.
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, Dot, IconButton, Skeleton, useKalmex } from '@kalmex/ui/react'
import { formatTime, localDay } from '../../lib/format.js'
import { refusalOf } from '../backend/refusal.js'
import { DayRow } from './Board.jsx'
import { dayEntries } from './dayLine.js'

/** The list's own head: the way back, what it is, its values, and its one main button. On a phone the window's bar
 *  carries the way back and the figure stands here. */
function Head({ title, figure, narrow, onClose, children, action }) {
  const { t } = useTranslation()
  return <header data-list-head="">
    {narrow ? <span data-list-figure=""><Data of="business">{figure}</Data></span>
      : <IconButton flat icon="back" label={t('deck.back')} data-list-back="" onClick={onClose} />}
    <h3>{title}</h3>
    <span data-list-values="">{children}</span>
    {action}
  </header>
}

function when(t, row) {
  const days = row.days ?? 0
  if (days > 1) return t('deck.days', { count: days })
  if (days === 1 || localDay(row.received_at) !== localDay()) return t('deck.yesterday')
  return formatTime(row.received_at)
}

function MailRow({ row, busy, later, accounts, store, tell, onOpenChat }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const draft = later ? null : row.draft
  const look = draft?.chat_id && (() => onOpenChat(draft.chat_id, draft.request_id))
  return <li data-mail={row.id} data-later={later || undefined} data-open={open || undefined}>
    {/* the whole row is the press: a waiting draft opens in the chat, any other mail shows all of its words here */}
    <Button flat data-mail-open="" aria-expanded={look ? undefined : String(open)} onClick={() => (look ? look() : setOpen(!open))}>
      <Data of="person" data-mail-from="">{row.from}</Data>
      <span data-mail-text=""><Data of="person" data-mail-subject="">{row.subject}</Data> <Data of="person">{row.snippet}</Data>
        {open && accounts > 1 && <Data of="person" data-mail-account="">{row.account}</Data>}</span>
      <span data-mail-when="" data-late={row.late || undefined}>{when(t, row)}</span>
    </Button>
    <span data-mail-does="">
      {later ? <>
        <span data-mail-state="">{t('deck.tomorrow')}</span>
        <Button compact flat onClick={async () => tell(await store.undoLater(row.id))}>{t('deck.undo')}</Button>
      </> : draft ? <>
        <span data-mail-state={draft.state}>{draft.state === 'waiting' ? <i data-ring="" aria-hidden="true" /> : <Dot pulse />}{t(draft.state === 'waiting' ? 'deck.ready' : 'deck.writing')}</span>
        {look && <Button compact icon="forward" onClick={look}>{t('deck.look')}</Button>}
      </> : <>
        {busy === 'failed' ? <span data-mail-state="">{t('deck.notStarted')}</span>
          : <Button variant="link" disabled={busy === 'starting'} onClick={async () => tell(await store.later(row.id))}>{t('deck.later')}</Button>}
        <Button compact disabled={busy === 'starting'} onClick={async () => tell(await store.draft(row.id))}>{t('deck.draft')}</Button>
      </>}
    </span>
  </li>
}

export function MailList({ store, mails, busy, later, number, narrow, onClose, onOpenChat }) {
  const { t } = useTranslation()
  const { toast } = useKalmex()
  const [all, setAll] = useState(false)
  useEffect(() => store.openMails(), [store])
  const tell = error => { if (error) toast(refusalOf(t, error, 'deck.failed').text); return error }
  const here = mails.rows.filter(row => !later.has(row.id))
  const free = here.filter(row => !row.draft)
  // while a mailbox is not read to its end nobody knows how many are late: each row still says it for itself
  const late = mails.more ? 0 : here.filter(row => row.late).length
  const everyOne = async () => {
    setAll(true)
    // one after the other; the first that does not start ends it, the rest would fail the same way
    for (const row of free) if (tell(await store.draft(row.id))) break
    setAll(false)
  }
  const waiting = mails.state === 'reading'
  return <section id="deck-list" data-list="mails" aria-label={t('deck.mails.title')} aria-busy={waiting || undefined}>
    <Head {...{ narrow, onClose }} title={t('deck.mails.title')} figure={waiting ? number?.count ?? '' : here.length + (mails.more ? '+' : '')}
      action={(free.length > 1 || all) && <Button compact variant="main" icon="chat" disabled={all} data-testid="deck-draft-all" onClick={everyOne}>
        {free.length < here.length ? t('deck.draftOthers', { count: free.length }) : t('deck.draftAll', { count: free.length })}</Button>}>
      {!waiting && <>
        {late > 0 && <b>{t('deck.mails.late', { count: late })}</b>}
        {mails.incomplete?.map(({ account }) => <span key={account} data-missing=""><Data of="person">{account}</Data> {t('deck.missing')}</span>)}
        {number?.unread > 0 && !narrow && <span>{t('deck.mails.unreadAll', { count: number.unread })}</span>}
      </>}
    </Head>
    {waiting ? <ul data-rows="">{Array.from({ length: Math.min(7, number?.count || 3) }, (_, i) => <li key={i} data-row-wait=""><Skeleton data-wait-line="" /><Skeleton data-wait-line="" /></li>)}</ul>
      : mails.state !== 'ok' ? <p data-list-none="">{t('deck.notRead')} <Button compact flat icon="reload" onClick={store.mailsAgain}>{t('deck.again')}</Button></p>
        : !mails.rows.length ? <p data-list-none="">{t('deck.mails.none')}</p>
          : <ul data-rows="">{mails.rows.map(row => <MailRow key={row.id} row={row} busy={busy.get(row.id)} later={later.has(row.id)}
            accounts={new Set(mails.rows.map(r => r.account)).size} {...{ store, tell, onOpenChat }} />)}</ul>}
  </section>
}

export function DayList({ day, unread, now, narrow, onClose, onTask }) {
  const { t } = useTranslation()
  const { timed, whole } = dayEntries(day, now)
  const events = day.filter(e => e.kind === 'event').length, tasks = day.length - events
  return <section id="deck-list" data-list="day" aria-label={t('deck.today')}>
    <Head {...{ narrow, onClose }} title={t('deck.today')} figure={day.length}>
      {events > 0 && <span>{t('deck.calendar.count', { count: events })}</span>}
      {tasks > 0 && <span>{t('deck.tasks.count', { count: tasks })}</span>}
    </Head>
    {day.length ? <ul data-rows="">{[...whole, ...timed].map(entry => <li key={entry.kind + entry.id}>
      <DayRow entry={entry} onTask={onTask} /></li>)}</ul>
      : <p data-list-none="">{t(unread ? 'deck.notRead' : 'deck.calendar.none')}</p>}
  </section>
}
