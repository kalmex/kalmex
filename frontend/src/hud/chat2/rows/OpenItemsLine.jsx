import { Fragment } from 'react'
import { Cluster, Data, Hint } from '@kalmex/ui/react'
import { Button, DocumentLink, IconButton } from '../../../lib/kit.js'
import { StatusLine } from './StatusLine.jsx'
import { chatHref } from '../../../lib/chatOutcome.js'
import { formatDateTime, LANGUAGE, localDay } from '../../../lib/format.js'

/** How many days ago an instant was, by the calendar of the business: 23:00 yesterday is yesterday, not "today". */
function daysAgo(instant) {
  const days = Math.round((Date.parse(localDay()) - Date.parse(localDay(instant))) / 86400000)
  return Number.isFinite(days) ? Math.max(0, days) : null
}
const age = days => new Intl.RelativeTimeFormat(LANGUAGE, { numeric: 'auto' }).format(-days, 'day')

export function openItemLabel(t, item) {
  const key = item.kind === 'approval' && item.email && !item.title ? 'email' : item.kind
  return t(`hud.chat2.openItems.${key}${item.title ? 'Named' : ''}`, { title: item.title })
}

export const openItemHref = item => chatHref(item.chat_id, item.request_id)
const kind = (t, item) => t(`hud.chat2.openItems.kind.${item.email ? 'email' : item.kind}`)
const status = (t, item) => t(`hud.chat2.openItems.status.${item.status}`)

export function OpenItemActions({ line, t, onOpen }) {
  return line.items.map(item => (
    <Cluster key={item.id} data-testid="chat2-listed-item">
      <Hint data-wrap><Data of="model">{item.title || kind(t, item)}</Data></Hint>
      {item.status === 'waiting'
        ? <Button compact variant="secondary" data-testid="chat2-open-item"
            onClick={() => onOpen(item.chat_id, item.request_id)}>{t('hud.chat2.openItems.open')}</Button>
        : <Hint>{status(t, item)}</Hint>}
    </Cluster>
  ))
}

/** The reminder under an answer without the cards of other chats: those stand beside the chat ("2 more in other chats"). What the person
 *  asked to have listed is an answer of its own and stays whole. */
export function withoutCards(line) {
  if (!line || line.listed) return line
  const items = line.items.filter(item => item.kind !== 'approval' || item.status !== 'waiting')
  return items.length ? { ...line, items } : null
}

export function OpenItemsLine({ line, t, onOpen, onWork, onDismiss }) {
  const waiting = line.items.some(item => item.status === 'waiting')
  const allWaiting = line.items.every(item => item.status === 'waiting')
  const dismissed = line.items.find(item => item.dismissed_at)?.dismissed_at
  return (
    <div role="status" data-testid="chat2-open-items"
      style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) auto', alignItems: 'start', gap: 'var(--k-gap-row)' }}>
      <StatusLine pulse={false}>
        {allWaiting && t('hud.chat2.openItems.waiting')}{' '}
        {line.items.map((item, index) => {
          const days = daysAgo(item.since_at)
          return (
            <Fragment key={item.id}>
              {index > 0 ? ', ' : null}
              <DocumentLink href={openItemHref(item)} onClick={event => {
                if (!onOpen || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
                event.preventDefault()
                onOpen(item.chat_id, item.request_id)
              }}>
                {allWaiting ? openItemLabel(t, item) : item.title ? <Data of="model">{item.title}</Data> : kind(t, item)}
              </DocumentLink>
              {!allWaiting && <> · {status(t, item)}</>}
              {item.status === 'waiting' && days !== null ? ` ${t('hud.chat2.openItems.since', { when: age(days) })}` : null}
            </Fragment>
          )
        })}
        {line.more > 0 && !onWork && <> {t('hud.chat2.openItems.more', { count: line.more })}</>}
        {line.more > 0 && onWork ? (
          <> <DocumentLink href="#work" onClick={event => { event.preventDefault(); onWork() }}>
            {t('hud.chat2.openItems.more', { count: line.more })}
          </DocumentLink></>
        ) : null}
        {dismissed && <> · {t('hud.chat2.openItems.dismissed', { when: formatDateTime(dismissed) })}</>}
      </StatusLine>
      {onDismiss && waiting && !dismissed && <IconButton icon="close" label={t('hud.chat2.openItems.dismiss')} onClick={onDismiss} />}
    </div>
  )
}
