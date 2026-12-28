// The mails of an answer as rows under it, the newest first: who, subject, time, and the whole row opens its mail (owner, 27 Dec: "adding
// links to the emails, open it"). The server sends them from the mailbox (services/mind/inbox.py), so no model writes a link or a time.
import { Data, Icon } from '@kalmex/ui/react'

const GMAIL = /^https:\/\/mail\.google\.com\/mail\//

/** Today the hour alone, this year without its year. `today`: the server's day in the same words ("27 Dec 2026"). */
export function shortTime(time, today) {
  const [day, hour] = String(time || '').split(', ')
  if (day === today) return hour || ''
  const year = String(today || '').split(' ')[2]
  return day.endsWith(` ${year}`) ? day.slice(0, -year.length - 1) : day
}

export function MailList({ notes, t }) {
  const note = (notes || []).find(n => n?.key === 'mail.list')
  const mails = (Array.isArray(note?.mails) ? note.mails : []).filter(m => GMAIL.test(m?.url))
  if (!mails.length) return null
  const boxes = mails.some(m => m.mailbox !== mails[0].mailbox)
  return (
    <ul className="cb-mails" data-testid="chat2-mails" aria-label={t('hud.chat2.mails')}>
      {mails.map(m => (
        <li key={m.id}>
          <a className="cb-mailrow" href={m.url} target="_blank" rel="noopener noreferrer" data-unread={m.unread ? '' : undefined} title={m.address}>
            <span className="cb-mailrow__who"><Data of="person">{m.who}</Data>{m.unread ? <span className="k-sr-only">{t('hud.chat2.mails.unread')}</span> : null}</span>
            <span className="cb-mailrow__what"><Data of="person">{m.subject}</Data>
              {m.start ? <small><Data of="person">{m.start}</Data></small> : null}
              {boxes ? <small><Data of="business">{m.mailbox}</Data></small> : null}</span>
            <time>{shortTime(m.time, note.today)}</time>
            <Icon name="open" />
          </a>
        </li>
      ))}
    </ul>
  )
}
