// The progress of the check of a model on the person's computer (S10.33 E8): a bar, the count and the time left worked out
// from the cases so far. Shown in the AI models window and as a row of the Work window: one look, one component.
import { useTranslation } from 'react-i18next'
import { Hint, Stack } from '@kalmex/ui/react'
import { leftWords, filled } from './checkLine.js'

export function CheckProgress({ check }) {
  const { t } = useTranslation()
  const left = leftWords(check.left_seconds)
  return (
    <Stack data-check-progress="">
      <progress max={1} value={filled(check)} aria-label={t('ws.ai.local.check.barLabel')} className="k-progress" />
      <Hint>{t('ws.ai.local.check.count', { n: check.n || 0, total: check.total })}{' '}
        {left ? t(left.key, left.params) : t('ws.ai.local.check.leftUnknown')}</Hint>
    </Stack>
  )
}
