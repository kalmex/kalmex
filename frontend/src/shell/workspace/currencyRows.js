// The rows of a currency list, one for the Region window and for a service's price: the currency's name in the person's
// language with its sign ("Euro - €"), found by its code too.
import { currencySign } from '../../lib/format.js'

/** items: [{ code, sign?, name? }] (sign and name: used when the browser does not know the currency).
 *  short: the closed list shows the code only. */
export function currencyRows(items, lang, t, short = false) {
  let names = null
  try { names = new Intl.DisplayNames([/-(XA|XB)$/i.test(lang) ? 'en' : lang], { type: 'currency' }) } catch { /* old browser */ }
  return items.map(({ code, sign, name: fallback }) => {
    let name = code
    try { name = names?.of(code) || code } catch { /* not a currency the browser knows */ }
    return { value: code, label: t('ws.settings.currencyRow', { name: name === code ? fallback || code : name, sign: sign || currencySign(code) }), words: code, data: 'business', ...(short ? { short: code } : {}) }
  }).sort((a, b) => a.label.localeCompare(b.label, lang))
}
