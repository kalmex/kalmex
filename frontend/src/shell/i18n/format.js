// Dates, numbers and money follow the workspace's country; the words around them follow the person's
// language. Built only on the browser's Intl, so every country's conventions come from the standard
// data (CLDR) instead of hand-written rules. Inside an open business whose settings are loaded,
// businessFormats() feeds them with the business's own time zone, currency and country (feature 1.3,
// lib/format.js holds the settings).
//
//   numbers, money, numeric dates   the country's own locale    (Germany: 1.234,56 / 1.234,56 EUR sign / 22.10.2026)
//   clock and weekday + date words  the language in that country when the browser knows it (en-DE: 13:06, Thu 22 Oct)

import { countryName, formatMoneyByKind } from '../../lib/format.js'
import { browserHints, guessCountry, regionFor } from '../workspace/regions.js'
import { testLocales } from '#test-locales'

function supported(tag) {
  try { return Intl.DateTimeFormat.supportedLocalesOf([tag]).length > 0 } catch { return false }
}

/** The two locales used for a person in a country. Test languages (en-XA, ar-XB) use plain English rules. */
export function localesFor(language = 'en', country) {
  const region = regionFor(country)
  const lang = String(language || 'en').split(/[-_]/)[0].toLowerCase()
  const isTest = /-(XA|XB)$/i.test(language || '')
  const words = !isTest && supported(`${lang}-${region.country}`) ? `${lang}-${region.country}` : (isTest ? 'en' : lang)
  return { region, numbers: region.locale, words }
}

/**
 * Formatters for one person and workspace.
 * options: { language, country, currency (defaults to the country's), timeZone (defaults to the browser's),
 *            words: optional function applied to outputs made of words (test languages mark them) }
 */
export function createFormats({ language = 'en', country, currency, timeZone, countryCodes = [], words: decorate = (s) => s } = {}) {
  const { region, numbers, words } = localesFor(language, country)
  const cur = currency || region.currency
  const tz = timeZone || undefined
  const cache = new Map()
  const fmt = (kind, locale, opts) => {
    const key = kind + '|' + locale + '|' + JSON.stringify(opts)
    if (!cache.has(key)) cache.set(key, kind === 'n' ? new Intl.NumberFormat(locale, opts) : new Intl.DateTimeFormat(locale, { timeZone: tz, ...opts }))
    return cache.get(key)
  }
  // the country's clock (12 or 24 hours), applied to the words locale
  const hourCycle = fmt('d', numbers, { hour: 'numeric' }).resolvedOptions().hourCycle
  const toDate = (d) => (d instanceof Date ? d : new Date(d))
  return {
    country: region.country,
    currency: cur,
    /** Gregorian year in the workspace time zone for stored calendar values. */
    year: (d) => Number(fmt('d', 'en', { year: 'numeric', calendar: 'gregory' }).format(toDate(d))),
    locales: { numbers, words },
    /** 22.10.2026 (DE), 10/22/2026 (US), 22.10.2026 (IL) */
    calendarDate: (d) => new Intl.DateTimeFormat(numbers, { year: 'numeric', month: '2-digit', day: '2-digit', timeZone: 'UTC' }).format(new Date(d + 'T00:00:00Z')),
    date: (d) => fmt('d', numbers, { year: 'numeric', month: '2-digit', day: '2-digit' }).format(toDate(d)),
    /** 13:06 or 1:06 PM, as the country tells the time (a 24-hour clock keeps two digits: 00:46, as the HUD did) */
    time: (d) => decorate(fmt('d', words, { hour: /h2[34]/.test(hourCycle) ? '2-digit' : 'numeric', minute: '2-digit', hourCycle }).format(toDate(d))),
    monthName: (month) => decorate(fmt('d', words, { month: 'long', timeZone: 'UTC' })
      .format(new Date(Date.UTC(2000, month - 1, 1)))),
    /** 5 Nov (en-DE), Nov 5 (en-US): a day this year in short form */
    dayMonth: (d) => decorate(fmt('d', words, { month: 'short', day: 'numeric' }).format(toDate(d))),
    /** Thu, Oct 22 (en-US), Thu 22 Oct (en-DE): the HUD clock's date line */
    weekdayDate: (d) => decorate(fmt('d', words, { weekday: 'short', month: 'short', day: 'numeric' }).format(toDate(d))),
    /** 1,234.5 (US), 1.234,5 (DE) */
    number: (n, opts = {}) => fmt('n', numbers, opts).format(Number(n)),
    /** $1,234.50 (US), 1.234,50 EUR sign (DE), CHF 1'234.50 (CH) */
    money: (n, currencyCode = cur) => formatMoneyByKind('money', Number(n), currencyCode, { locale: numbers }),
    rate: (n, currencyCode = cur) => formatMoneyByKind('rate', n, currencyCode, { locale: numbers }),
    /** a ceiling (the most that may be spent), rounded up to the currency's smallest shown unit, never below it:
     *  0.823716 is $0.83 */
    ceiling: (n, currencyCode = cur) => formatMoneyByKind('approval', Number(n), currencyCode, { locale: numbers }),
    percent: (n) => fmt('n', numbers, { style: 'percent', maximumFractionDigits: 1 }).format(Number(n)),
    /** the calendar day of an instant on this clock, as YYYY-MM-DD (is it today here?)*/
    dayKey: (d) => fmt('d', 'en-CA', { year: 'numeric', month: '2-digit', day: '2-digit' }).format(toDate(d)),
    /** the hour of the day on this clock (the HUD's greeting) */
    hour: (d) => { const h = parseInt(fmt('d', 'en-GB', { hour: '2-digit', hourCycle: 'h23' }).format(toDate(d)), 10); return Number.isNaN(h) ? toDate(d).getHours() : h % 24 },
    /** A country's name in the person's language (Intl.DisplayNames), e.g. "Germany". */
    countryName: (code) => {
      const lang = /-(XA|XB)$/i.test(language) ? 'en' : language
      const name = countryName(code, lang, countryCodes)
      return name ? decorate(name) : ''
    }
  }
}

// direction marks (LRM, RLM, ALM) and the narrow spaces (no-break, narrow no-break) Intl puts in numbers
const MARKS = new RegExp('[' + String.fromCharCode(0x200e, 0x200f, 0x061c) + ']', 'g')
const SPACES = new RegExp('[' + String.fromCharCode(0x00a0, 0x202f) + ']', 'g')

/** The formatters the app uses: createFormats, with the test languages' words marked. */
export function createAppFormats(options = {}) {
  return createFormats({ ...options, words: testLocales[options.language]?.words })
}

/**
 * The formatters inside an open business: the same formatters (the country's
 * conventions, the person's words, the HUD's look), fed with the BUSINESS's settings as lib/format.js
 * holds them (localeSettings, loaded from GET /workspace/settings): its time zone, its currency and its
 * country. Money rounds by Intl's default (halves away from zero), the rule lib/format.js and the server
 * share.
 */
export function businessFormats({ language, settings }) {
  const s = settings || {}
  return { ...createAppFormats({ language, country: s.country, currency: s.currency, timeZone: s.timezone, countryCodes: s.country_codes }), country: s.country, business: true }
}

/**
 * The ONE rule of which formatters the app uses (the workspace provider's, and the fallback of a screen drawn without
 * it): inside an open business whose settings are loaded, the business's (businessFormats); before that, the
 * workspace's country (else the one the browser suggests) with the browser's clock.
 */
export function formatsFor({ language, workspace = null, locale = null, localeFor = null } = {}) {
  const country = workspace?.country || guessCountry(browserHints())
  if (localeFor && workspace && localeFor === workspace.id) return businessFormats({ language, settings: locale })
  return createAppFormats({ language, country, currency: workspace?.currency })
}

/** Remove the invisible direction marks and narrow spaces Intl adds, for comparing in tests. */
export function plain(s) {
  return String(s).replace(MARKS, '').replace(SPACES, ' ').trim()
}
