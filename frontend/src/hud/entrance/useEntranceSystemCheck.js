import { useKalmex } from '@kalmex/ui/react'
import { useTranslation } from 'react-i18next'
import { allGreen } from './systemCheck.js'
import { useCheckResult } from './useCheckResult.js'

export function useEntranceSystemCheck(options) {
  const { toast } = useKalmex()
  const { t } = useTranslation()
  return useCheckResult({ ...options, notify: rows => (options.onStatus || toast)(t(allGreen(rows) ? 'check.clear' : 'check.pending')) })
}
