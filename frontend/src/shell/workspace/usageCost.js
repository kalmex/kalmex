import i18n from 'i18next'
import { formatMoneyByKind } from '../../lib/format.js'

/** A model call costs fractions of a cent: the app's one cost format (lib/format.js formatCost), so a tiny
 *  amount never reads as zero and a cent never as four decimals. */
export function cost(amount, currency) {
  return formatMoneyByKind('cost', Number(amount) || 0, currency, { under: (floor) => i18n.t('ws.why.under', { amount: floor }) })
}

/** A month's total: the same cost format (whole cents, two digits under a cent). */
export function total(amount, currency) {
  return cost(amount, currency)
}
