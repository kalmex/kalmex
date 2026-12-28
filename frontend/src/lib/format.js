// The one date, time and money formatting helper of the web app.
//
// Every date, time and amount a screen shows goes through here, in the ACTIVE WORKSPACE's time zone
// and currency and the person's language (lib/workspaceSettings.js loads them from
// GET /workspace/settings and GET /me/preferences). No screen names a time zone or a currency
// itself (tools/guards/locale_scan.py checks it). The browser's own Intl does the work, so every
// time zone and currency the browser knows is supported, with the right signs, separators and
// daylight-saving rules.
//
//   formatDateTime(iso)            '24 Oct 2026, 09:00' in the workspace's zone ({ seconds: true }: 09:00:12)
//   formatDate(iso), formatTime(iso), formatWeekdayTime(iso)
//   localDay(iso)                  '2026-10-24' (the workspace's calendar day)
//   zoneLabel()                    'New York time'
//   formatMoney(1234.5)            '$1,234.50' in a US dollar workspace
//   formatMoney(350, code)         an amount in its own currency
//   formatReportMoney(n)           an amount in the currency totals are shown in
//   formatCost(0.0056, code)       '$0.0056': the cost of AI work (cents, or two digits under a cent)
//   currencySign(code), moneyWord(n, code), parseAmount('350 ...')

const DEFAULTS = { timezone: 'UTC', currency: 'USD', report_currency: null, language: 'en', week_start: 'monday' }
const RTL = ['he', 'ar', 'fa', 'ur', 'yi']

let settings = { ...DEFAULTS }
let personLanguage = null
const listeners = new Set()

function emit() {
  for (const fn of [...listeners]) { try { fn(settings) } catch { /* one listener must not stop the rest */ } }
}

function validZone(tz) {
  try { new Intl.DateTimeFormat('en', { timeZone: tz }); return true } catch { return false }
}

function validCurrency(code) {
  try { new Intl.NumberFormat('en', { style: 'currency', currency: code }); return /^[A-Z]{3}$/.test(code) } catch { return false }
}

// The workspace's settings, from GET /workspace/settings (unknown or broken values fall back).
export function setLocaleSettings(next = {}) {
  const tz = typeof next.timezone === 'string' && validZone(next.timezone) ? next.timezone : DEFAULTS.timezone
  const cur = typeof next.currency === 'string' && validCurrency(next.currency.toUpperCase()) ? next.currency.toUpperCase() : DEFAULTS.currency
  const rep = typeof next.report_currency === 'string' && validCurrency(next.report_currency.toUpperCase()) ? next.report_currency.toUpperCase() : null
  settings = { ...DEFAULTS, ...next, timezone: tz, currency: cur, report_currency: rep,
    language: typeof next.language === 'string' ? next.language.toLowerCase() : DEFAULTS.language }
  emit()
}

// The person's own interface language (GET /me/preferences); null = the workspace's language.
export function setPersonLanguage(code) {
  personLanguage = typeof code === 'string' && code ? code.toLowerCase().split('-')[0] : null
  emit()
}

export function localeSettings() { return settings }
export function subscribeLocale(fn) { listeners.add(fn); return () => listeners.delete(fn) }
export function resetLocale() { settings = { ...DEFAULTS }; personLanguage = null; emit() }

export function zone() { return settings.timezone }
export function lang() { return (personLanguage || settings.language || 'en').split('-')[0] }
export function dir() { return RTL.includes(lang()) ? 'rtl' : 'ltr' }
export function currency() { return settings.currency }
export function reportCurrency() { return settings.report_currency || settings.currency }

// ------------------------------------------------------------------ time

function toDate(value) {
  if (value == null || value === '') return null
  if (value instanceof Date) return isNaN(value) ? null : value
  if (typeof value === 'number') { const d = new Date(value); return isNaN(d) ? null : d }
  let text = String(value).trim()
  // a bare date is a calendar day, not midnight UTC: show it as that day in every zone
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) return { day: text }
  // timestamps without an offset come from the server in UTC
  if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(text)) text = text.replace(' ', 'T') + 'Z'
  const d = new Date(text)
  return isNaN(d) ? null : d
}

const cache = new Map()
function fmt(kind, opts, timeZone = zone()) {
  const key = kind + '|' + lang() + '|' + timeZone + '|' + JSON.stringify(opts)
  let f = cache.get(key)
  if (!f) {
    f = new Intl.DateTimeFormat(lang(), { timeZone, hourCycle: 'h23', ...opts })
    cache.set(key, f)
    if (cache.size > 200) cache.delete(cache.keys().next().value)
  }
  return f
}

function dayOnly(day, opts) {
  // a calendar day: format it at noon UTC in UTC, so no zone moves it to the day before
  const d = new Date(day + 'T12:00:00Z')
  return new Intl.DateTimeFormat(lang(), { timeZone: 'UTC', ...opts }).format(d)
}

const STYLES = {
  short: { weekday: 'short', day: 'numeric', month: 'short' },
  medium: { day: 'numeric', month: 'short', year: 'numeric' },
  long: { day: 'numeric', month: 'long', year: 'numeric' },
  full: { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' },
  numeric: { day: '2-digit', month: '2-digit', year: 'numeric' },
  day_month: { day: 'numeric', month: 'short' },
  weekday: { weekday: 'short' },
  weekday_long: { weekday: 'long' },
  month: { month: 'short' },
}

export function formatDate(value, { style = 'medium', timeZone } = {}) {
  const d = toDate(value)
  if (!d) return ''
  const opts = STYLES[style] || STYLES.medium
  return d.day ? dayOnly(d.day, opts) : fmt('d', opts, timeZone).format(d)
}

export function formatTime(value, { seconds = false, timeZone } = {}) {
  const d = toDate(value)
  if (!d || d.day) return ''
  return fmt('t', { hour: '2-digit', minute: '2-digit', ...(seconds ? { second: '2-digit' } : {}) }, timeZone).format(d)
}

export function formatDateTime(value, { style = 'medium', seconds = false, timeZone } = {}) {
  const d = toDate(value)
  if (!d) return ''
  if (d.day) return formatDate(value, { style })
  const text = `${formatDate(d, { style, timeZone })}, ${formatTime(d, { seconds, timeZone })}`
  return text
}

// An instant beside a name in a list: the hour when it is today, else the day, and the year only when it is another one.
export function formatRecent(value) {
  const day = localDay(value), today = localDay()
  return day === today ? formatTime(value) : formatDate(value, { style: day.slice(0, 4) === today.slice(0, 4) ? 'day_month' : 'medium' })
}

export function formatWeekdayTime(value) {
  const d = toDate(value)
  if (!d || d.day) return formatDate(value, { style: 'full' })
  const day = fmt('w', { weekday: 'long', day: 'numeric', month: 'long' }).format(d)
  return lang() === 'he' ? `${day} בשעה ${formatTime(d)}` : `${day} at ${formatTime(d)}`
}

// The workspace's calendar day of an instant, 'YYYY-MM-DD'.
export function localDay(value = new Date()) {
  const d = toDate(value)
  if (!d) return ''
  if (d.day) return d.day
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-CA', { timeZone: zone(), year: 'numeric', month: '2-digit', day: '2-digit' })
    .formatToParts(d).map(p => [p.type, p.value]))
  return `${parts.year}-${parts.month}-${parts.day}`
}

// Hours and minutes of an instant on the workspace's wall clock (for schedules).
export function wallClock(value = new Date()) {
  const d = toDate(value)
  if (!d || d.day) return { hour: 0, minute: 0 }
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-GB', { timeZone: zone(), hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
    .formatToParts(d).map(p => [p.type, p.value]))
  return { hour: Number(parts.hour), minute: Number(parts.minute) }
}

export function zoneCity() {
  const tz = zone()
  if (tz === 'UTC' || tz === 'Etc/UTC') return 'UTC'
  return tz.split('/').pop().replace(/_/g, ' ')
}

export function zoneLabel() {
  const city = zoneCity()
  if (city === 'UTC') return 'UTC'
  if (lang() === 'en') return `${city} time`
  // another language: the zone's own name in that language from the browser ("שעון ישראל"), never an English city
  try {
    const part = new Intl.DateTimeFormat(lang(), { timeZone: zone(), timeZoneName: 'longGeneric' }).formatToParts(new Date())
      .find((p) => p.type === 'timeZoneName')
    if (part && part.value && !/^GMT/.test(part.value)) return part.value
  } catch { /* an old browser: the city below */ }
  return city
}

// ------------------------------------------------------------------ money

const moneyCache = new Map()
function numberFormat(code, opts, locale = lang()) {
  const key = locale + '|' + code + '|' + JSON.stringify(opts)
  let f = moneyCache.get(key)
  if (!f) {
    // THE rounding rule, the same as the server's (services/locale_format.round_money): the amount's
    // shortest decimal form rounded half away from zero ('halfExpand', Intl's default, named here)
    try { f = new Intl.NumberFormat(locale, { style: 'currency', currency: code, roundingMode: 'halfExpand', ...opts }) }
    catch { f = new Intl.NumberFormat(locale, { maximumFractionDigits: 2, roundingMode: 'halfExpand', ...opts }) }
    moneyCache.set(key, f)
  }
  return f
}

export function formatMoney(amount, code = currency(), { decimals, compact = false, locale, roundingMode } = {}) {
  if (amount == null || amount === '') return ''
  const n = Number(amount)
  if (!Number.isFinite(n)) return String(amount)
  const c = (code || currency()).toUpperCase()
  const opts = roundingMode ? { roundingMode } : {}
  if (decimals != null) { opts.minimumFractionDigits = decimals; opts.maximumFractionDigits = decimals }
  else if (compact && Number.isInteger(n)) { opts.minimumFractionDigits = 0; opts.maximumFractionDigits = 0 }
  return numberFormat(c, opts, locale).format(n)
}

// THE cost of AI work (a reply, a charge, a month's spending), the one formatter every screen uses: whole
// cents from one cent up; under a cent two significant digits ($0.0056), never a row of fixed decimals or a
// zero for work that cost something; under a hundredth of a cent, `under(amount)` words it ("under $0.0001").
// The currency's sign, its side and the separators follow the person's language (Intl).
export function formatCost(amount, code = currency(), { under, locale } = {}) {
  if (amount == null || amount === '') return ''
  const n = Number(amount)
  if (!Number.isFinite(n)) return String(amount)
  const a = Math.abs(n)
  if (a === 0 || a >= 0.01) return formatMoney(n, code, { decimals: 2, locale })
  if (a < 0.0001) {
    const floor = formatMoney(0.0001, code, { decimals: 4, locale })
    return under ? under(floor) : `< ${floor}`
  }
  return numberFormat((code || currency()).toUpperCase(), { maximumSignificantDigits: 2 }, locale).format(n)
}

export function formatCeiling(amount, code = currency(), { locale } = {}) {
  return formatMoney(amount, code, { locale, roundingMode: 'ceil' })
}

export function formatAmount(amount, code = currency(), { locale } = {}) {
  if (amount == null || amount === '') return ''
  const n = Number(amount)
  if (!Number.isFinite(n)) return String(amount)
  const c = (code || currency()).toUpperCase()
  const { maximumFractionDigits } = numberFormat(c, {}, locale).resolvedOptions()
  if (n === 0 || Math.abs(n) >= 10 ** -maximumFractionDigits) {
    return formatMoney(n, c, { compact: true, locale })
  }
  return numberFormat(c, { maximumSignificantDigits: 2 }, locale).format(n)
}

export function formatRate(amount, code = currency(), { locale } = {}) {
  if (amount == null || amount === '') return ''
  const n = Number(amount)
  if (!Number.isFinite(n)) return String(amount)
  const c = (code || currency()).toUpperCase()
  const { maximumFractionDigits: minimum } = numberFormat(c, {}, locale).resolvedOptions()
  const exponent = Number(n.toExponential().split('e')[1])
  const places = n === 0 ? minimum : Math.max(minimum, 2 - exponent)
  const digits = places > 100 ? { maximumSignificantDigits: 3 }
    : { minimumFractionDigits: minimum, maximumFractionDigits: places }
  return numberFormat(c, digits, locale).format(n === 0 ? 0 : n)
}

const moneyFormats = {
  money: formatMoney,
  cost: formatCost,
  approval: formatCeiling,
  worked: formatAmount,
  rate: formatRate,
}

export function formatMoneyByKind(kind, amount, code, options) {
  return moneyFormats[kind](amount, code, options)
}

export function formatReportMoney(amount, opts) { return formatMoneyByKind('money', amount, reportCurrency(), opts) }

export function currencySign(code = currency()) {
  try {
    const part = new Intl.NumberFormat(lang(), { style: 'currency', currency: code, currencyDisplay: 'narrowSymbol' })
      .formatToParts(0).find(p => p.type === 'currency')
    return part ? part.value : code
  } catch { return code }
}

// The spoken name of a currency ('dollars'), from the browser's own names.
export function moneyWord(count = 2, code = currency()) {
  try {
    const name = new Intl.DisplayNames([lang()], { type: 'currency' }).of(code) || code
    if (lang() !== 'en') return name
    const last = name.split(' ').pop().toLowerCase()
    return Math.abs(Number(count)) === 1 ? last : (last.endsWith('s') ? last : last + 's')
  } catch { return code }
}

// '1,250.00 X', 'X350', '350' -> { amount, sign } (any currency sign the browser knows; the caller
// decides the currency, by default the workspace's).
export function parseAmount(text) {
  const raw = String(text ?? '').trim()
  if (!raw) return { amount: null, sign: null }
  const sign = (raw.match(/\p{Sc}/u) || [null])[0]
  const cleaned = raw.replace(/[^\d.,-]/g, '').replace(/,/g, '')
  const m = cleaned.match(/-?\d+(?:\.\d+)?/)
  return { amount: m ? Number(m[0]) : null, sign }
}

// Text that may carry an amount in any currency sign, for highlighting (no currency named here).
export const MONEY_IN_TEXT = /\p{Sc}\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s?\p{Sc}/u

// ------------------------------------------------------------------ the browser's own date formatting

// Code that formats a Date with the browser's toLocaleString / toLocaleDateString / toLocaleTimeString
// and names no time zone gets the BUSINESS's zone, not the browser's (installed once in main.jsx), so a
// screen written before this helper still shows the business's time. Code that names a zone keeps it.
const NATIVE = typeof Date !== 'undefined' ? {
  string: Date.prototype.toLocaleString, date: Date.prototype.toLocaleDateString, time: Date.prototype.toLocaleTimeString,
} : null

function zoned(opts) {
  if (opts && opts.timeZone) return opts
  return { ...(opts || {}), timeZone: zone() }
}

export function installDateDefaults() {
  if (!NATIVE || Date.prototype.toLocaleString.kalmexZoned) return
  const wrap = native => {
    const fn = function (locales, opts) { return native.call(this, locales, zoned(opts)) }
    fn.kalmexZoned = true
    return fn
  }
  Date.prototype.toLocaleString = wrap(NATIVE.string)
  Date.prototype.toLocaleDateString = wrap(NATIVE.date)
  Date.prototype.toLocaleTimeString = wrap(NATIVE.time)
}

// An instant as the business's wall-clock digits, 'YYYY-MM-DDTHH:MM:00' (a stored reminder comes back
// as an instant; screens that place it on a day or show its hour read these digits).
export function wallStamp(value = new Date()) {
  const d = toDate(value)
  if (!d) return ''
  if (d.day) return d.day
  const { hour, minute } = wallClock(d)
  return `${localDay(d)}T${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}:00`
}

/** Country names are limited to the codes served by workspace settings. */
export function countryName(value, language, codes = settings.country_codes || []) {
  const code = String(value || '').toUpperCase()
  if (!codes.includes(code)) return ''
  try { return new Intl.DisplayNames([language], { type: 'region' }).of(code) || code } catch { return code }
}

// The business's place in English, from its settings (ad sheets, briefs).
export function businessPlace() {
  const city = settings.region_city?.name
  const country = countryName(settings.country, 'en')
  return [city, country].filter(Boolean).join(', ') || '(the market you sell in)'
}

export function languageName(code = settings.language || 'en') {
  try { return new Intl.DisplayNames(['en'], { type: 'language' }).of(String(code).split('-')[0]) || code } catch { return code }
}

// A compact stamp on the business's clock, 'YYYY-MM-DD HH:MM' (lists that showed the raw stamp).
export function formatStamp(value) {
  return wallStamp(value).slice(0, 16).replace('T', ' ')
}

// The first day of the business's week as a Date.getDay() number (Sunday 0, Monday 1, Saturday 6).
export function weekStartDay() {
  return { sunday: 0, monday: 1, friday: 5, saturday: 6 }[settings.week_start] ?? 1
}

// The business's wall clock as a plain Date whose LOCAL fields (getFullYear ... getMinutes, getDay)
// are the business's: for calendar grids and greetings that do date arithmetic with Date.
export function wallDate(value = new Date()) {
  const d = toDate(value)
  if (!d) return null
  if (d.day) { const [y, m, dd] = d.day.split('-').map(Number); return new Date(y, m - 1, dd) }
  const p = Object.fromEntries(new Intl.DateTimeFormat('en-CA', { timeZone: zone(), year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).formatToParts(d).map(x => [x.type, x.value]))
  return new Date(Number(p.year), Number(p.month) - 1, Number(p.day), Number(p.hour), Number(p.minute), Number(p.second))
}
