// The one state of a provider's key, drawn the same everywhere (S10.33 point 8g): grey Not set, moving Testing..., green
// Works (checked when), red with the reason in words, amber Saved but could not be tested. Green only when a real call worked:
// a key that is saved and never tested is amber, never green. The server's word is `keys[provider]` of GET /ai/state.
import { useTranslation } from 'react-i18next'
import { Chip } from '@kalmex/ui/react'
import { formatDateTime } from '../../lib/format.js'
import { KEY_LOOK, keyWord } from './keyWord.js'

export function KeyState({ held, testing, server, provider }) {
  const { t } = useTranslation()
  const word = keyWord({ held, testing, server })
  const when = word === 'ok' && server && server.checked_at ? formatDateTime(server.checked_at) : ''
  return (
    <span data-key-state={word} data-provider={provider} aria-busy={word === 'testing' ? 'true' : undefined}>
      <Chip state={KEY_LOOK[word]}>{word === 'ok' && when ? t('ws.ai.keyState.ok', { when }) : t(`ws.ai.keyState.${word}`)}</Chip>
    </span>
  )
}
