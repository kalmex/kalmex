// A count of decisions waiting across this person's chats, separate from running jobs.
import { useTranslation } from 'react-i18next'
import { Data, Hint, IconButton } from '@kalmex/ui/react'
import { useWaiting } from './waiting.js'

export function WorkLauncher({ open, onOpen }) {
  const { t } = useTranslation()
  const { body } = useWaiting()
  const count = body?.count
  const badge = body?.cut ? body.rows.length + '+' : count
  const label = body?.cut ? t('hud.chat2.openItems.cut') : null
  return (
    <span className="hud-work-launcher">
      <IconButton icon="tasks" data-testid="work-launcher" data-count={body ? String(badge) : undefined}
        label={label || (body ? t('hud.work.labelCount', { count }) : t('hud.work.label'))}
        title={label || (body ? t('hud.work.titleCount', { count }) : t('hud.work.title'))}
        aria-expanded={!!open} onClick={onOpen} />
      {body ? <span aria-hidden="true" className="hud-work-count"><Hint><Data of="business">{badge}</Data></Hint></span> : null}
    </span>
  )
}
