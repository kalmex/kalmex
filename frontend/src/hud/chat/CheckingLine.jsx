import { Hint } from '@kalmex/ui/react'

export function CheckingLine({ visible, t }) {
  return <Hint aria-hidden="true" data-testid={visible ? 'chat-checking' : undefined}>
    {visible ? t('chat.wait.checking') : null}
  </Hint>
}

// Keep the live region mounted when the visual line moves from an outbox row to
// its confirmed position. Announce only an insertion, never removal.
export function CheckingAnnouncement({ visible, t }) {
  return <span className="k-sr-only" aria-live="polite" aria-relevant="additions">
    {visible ? <span>{t('chat.wait.checking')}</span> : null}
  </span>
}
