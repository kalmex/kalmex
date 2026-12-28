import { Button, Hint, Stack } from '../../lib/kit.js'
import { refusalOf } from '../../shell/backend/refusal.js'
import { Refusal } from '../../shell/ui/refusal.jsx'
import { useTranslation } from 'react-i18next'
import { openItemLabel } from '../chat2/rows/OpenItemsLine.jsx'
import { useWaiting } from './waiting.js'

export function OpenItems({ onOpen, onWork }) {
  const { t } = useTranslation()
  const { body, error } = useWaiting()
  return (
    <Stack data-testid="waiting-items">
      {error && <Refusal value={refusalOf(t, error, 'hud.work.waitingUnread')} />}
      {body && !body.rows.length ? <Hint>{t('hud.chat2.openItems.empty')}</Hint> : null}
      {body?.rows.map(item => (
        <Button key={item.id} variant="ghost" onClick={() => onOpen(item.chat_id, item.request_id)}>
          {openItemLabel(t, item)}
        </Button>
      ))}
      {body?.cut ? <Hint>{t('hud.chat2.openItems.cut')}</Hint> : null}
      <Button variant="link" onClick={onWork}>{t('hud.work.center')}</Button>
    </Stack>
  )
}
