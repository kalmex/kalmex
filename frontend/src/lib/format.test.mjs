// THE ONE FORMATTING HELPER: every date, time and amount in the workspace's own time
// zone, currency and language - and no time zone or currency named anywhere else in the web app
// (tools/guards/locale_scan.py).
//
// Run:  node src/lib/format.test.mjs

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  setLocaleSettings, setPersonLanguage, resetLocale, subscribeLocale, zone, lang, dir, currency, reportCurrency,
  formatDate, formatTime, formatDateTime, formatWeekdayTime, localDay, wallClock, zoneCity, zoneLabel,
  formatMoney, formatReportMoney, currencySign, moneyWord, parseAmount, MONEY_IN_TEXT,
  wallStamp, wallDate, weekStartDay, formatStamp,
} from './format.js'

const NEW_YORK = { timezone: 'America/New_York', currency: 'USD', language: 'en' }
const JERUSALEM = { timezone: 'Asia/Jerusalem', currency: 'ILS', report_currency: 'USD', language: 'en' }
// Hebrew output carries direction marks; compare what a reader sees.
const seen = text => text.replace(/[‎‏\s]/g, '')

test('one instant, two workspaces: each shows its own wall clock', () => {
  const at = '2026-10-24T13:00:00Z'
  setLocaleSettings(NEW_YORK)
  assert.equal(formatDateTime(at), 'Oct 24, 2026, 09:00')
  assert.equal(formatTime(at), '09:00')
  assert.equal(formatDateTime(at, { withZone: true }), 'Oct 24, 2026, 09:00')
  assert.equal(formatWeekdayTime(at), 'Saturday, October 24 at 09:00')
  assert.deepEqual(wallClock(at), { hour: 9, minute: 0 })
  setLocaleSettings(JERUSALEM)
  assert.equal(formatDateTime(at), 'Oct 24, 2026, 16:00')
  assert.equal(formatTime(at), '16:00')
  assert.equal(formatDateTime(at, { withZone: true }), 'Oct 24, 2026, 16:00')
  assert.deepEqual(wallClock(at), { hour: 16, minute: 0 })
})

test('date styles, and a bare calendar day never moves to the day before', () => {
  setLocaleSettings(NEW_YORK)
  const at = '2026-10-24T13:00:00Z'
  assert.equal(formatDate(at), 'Oct 24, 2026')
  assert.equal(formatDate(at, { style: 'short' }), 'Sat, Oct 24')
  assert.equal(formatDate(at, { style: 'numeric' }), '10/24/2026')
  assert.equal(formatDate(at, { style: 'full' }), 'Saturday, October 24, 2026')
  assert.equal(formatDate('2026-10-24'), 'Oct 24, 2026')            // midnight UTC would be the 23rd in New York
  assert.equal(formatDateTime('2026-10-24'), 'Oct 24, 2026')
  assert.equal(formatTime('2026-10-24'), '')
  assert.equal(formatDateTime('2026-10-24 13:00:00'), 'Oct 24, 2026, 09:00')   // server stamps without an offset are UTC
  assert.equal(formatDateTime(''), '')
  assert.equal(formatDateTime('not a date'), '')
})

test('the US daylight-saving change (1 Nov 2026) moves the offset, not the wall clock', () => {
  setLocaleSettings(NEW_YORK)
  assert.equal(formatTime('2026-10-31T13:00:00Z'), '09:00')   // EDT, UTC-4
  assert.equal(formatTime('2026-11-02T14:00:00Z'), '09:00')   // EST, UTC-5
  assert.equal(formatTime('2026-11-02T13:00:00Z'), '08:00')   // the same UTC hour is an hour earlier now
  assert.equal(formatTime('2026-11-01T05:59:00Z'), '01:59')   // 01:59 EDT ...
  assert.equal(formatTime('2026-11-01T06:00:00Z'), '01:00')   // ... and the clock goes back to 01:00 EST
  assert.equal(formatTime('2026-11-01T13:59:00Z'), '08:59')
  assert.equal(formatTime('2026-11-01T14:00:00Z'), '09:00')
})

test('the calendar day turns at the workspace\'s midnight', () => {
  setLocaleSettings(NEW_YORK)
  assert.equal(localDay('2026-10-24T03:59:00Z'), '2026-10-23')   // 23:59 in New York
  assert.equal(localDay('2026-10-24T04:00:00Z'), '2026-10-24')   // 00:00 in New York
  assert.equal(localDay('2026-10-24'), '2026-10-24')
  assert.equal(localDay('broken'), '')
  setLocaleSettings(JERUSALEM)
  assert.equal(localDay('2026-10-24T20:59:00Z'), '2026-10-24')   // 23:59 in Jerusalem
  assert.equal(localDay('2026-10-24T21:00:00Z'), '2026-10-25')   // 00:00 in Jerusalem
})

test('zone labels name the workspace\'s city, or UTC', () => {
  setLocaleSettings(NEW_YORK)
  assert.equal(zone(), 'America/New_York')
  assert.equal(zoneCity(), 'New York')
  assert.equal(zoneLabel(), 'New York time')
  setLocaleSettings(JERUSALEM)
  assert.equal(zoneLabel(), 'Jerusalem time')
  setLocaleSettings({})
  assert.equal(zone(), 'UTC')
  assert.equal(zoneLabel(), 'UTC')
  setLocaleSettings({ timezone: 'Not/A_Zone' })
  assert.equal(zone(), 'UTC')                                       // an unknown zone falls back, never throws
})

test('money in its own currency, in English and in Hebrew', () => {
  setLocaleSettings({ ...NEW_YORK, language: 'en' })
  assert.equal(formatMoney(1234.5, 'USD'), '$1,234.50')
  assert.equal(formatMoney(1234.5, 'ILS'), '₪1,234.50')
  assert.equal(formatMoney(1234.5, 'EUR'), '€1,234.50')
  assert.equal(formatMoney(1234.5), '$1,234.50')                   // no code: the workspace's currency
  assert.equal(formatMoney(350, 'ILS', { compact: true }), '₪350')
  assert.equal(formatMoney(1200, 'USD', { decimals: 0 }), '$1,200')
  assert.equal(formatMoney(null), '')
  assert.equal(formatMoney('abc'), 'abc')
  setLocaleSettings({ ...NEW_YORK, language: 'he' })
  assert.equal(dir(), 'rtl')
  assert.equal(seen(formatMoney(1234.5, 'USD')), '1,234.50$')
  assert.equal(seen(formatMoney(1234.5, 'ILS')), '1,234.50₪')
  assert.equal(seen(formatMoney(1234.5, 'EUR')), '1,234.50€')
})

test('one rounding rule with the server: halves away from zero (JPY 1,234.5 is 1,235)', () => {
  setLocaleSettings(NEW_YORK)
  const { cases } = JSON.parse(readFileSync(new URL('./roundingCases.json', import.meta.url), 'utf8'))
  assert.ok(cases.length >= 10)
  // Intl puts a no-break space between a currency code and the number; the cases write a plain one
  for (const [code, amount, shown] of cases) assert.equal(formatMoney(amount, code).replace(/\u00a0/g, ' '), shown, `${code} ${amount}`)
})

test('a stored reminder (an instant) on the business clock, and the business week', () => {
  setLocaleSettings({ ...NEW_YORK, week_start: 'sunday' })
  // 09:00 New York on both sides of the US autumn change, as the database returns it
  assert.equal(wallStamp('2026-10-30T13:00:00+00:00'), '2026-10-30T09:00:00')
  assert.equal(wallStamp('2026-11-02T14:00:00+00:00'), '2026-11-02T09:00:00')
  assert.equal(formatStamp('2026-10-23T02:37:00+00:00'), '2026-10-22 22:37')   // not the raw UTC stamp
  assert.equal(formatStamp(null), '')
  assert.equal(weekStartDay(), 0)
  // 21:46 New York is already the next day in Asia: the wall date stays New York's
  const d = wallDate('2026-10-24T01:46:00Z')
  assert.equal(`${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()} ${d.getHours()}:${d.getMinutes()}`, '2026-10-23 21:46')
  setLocaleSettings({ timezone: 'Asia/Kolkata', currency: 'JPY', language: 'en', week_start: 'monday' })
  assert.equal(wallStamp('2026-11-02T03:30:00Z'), '2026-11-02T09:00:00')
  assert.equal(weekStartDay(), 1)
  resetLocale()
})

test('the report currency is the workspace\'s own unless it chose another one', () => {
  setLocaleSettings(NEW_YORK)
  assert.equal(currency(), 'USD')
  assert.equal(reportCurrency(), 'USD')
  setLocaleSettings({ ...JERUSALEM, currency: 'ils', report_currency: 'usd' })
  assert.equal(currency(), 'ILS')
  assert.equal(reportCurrency(), 'USD')
  assert.equal(formatReportMoney(10), '$10.00')
  setLocaleSettings({ currency: 'XX1' })
  assert.equal(currency(), 'USD')                                    // an unknown currency falls back
})

test('currency signs and spoken names come from the browser', () => {
  setLocaleSettings({ ...NEW_YORK, language: 'en' })
  assert.equal(currencySign(), '$')
  assert.equal(currencySign('ILS'), '₪')
  assert.equal(currencySign('EUR'), '€')
  assert.equal(moneyWord(2, 'USD'), 'dollars')
  assert.equal(moneyWord(1, 'ILS'), 'shekel')
  assert.equal(moneyWord(5, 'EUR'), 'euros')
  setLocaleSettings(JERUSALEM)
  assert.equal(currencySign(), '₪')
})

test('amounts are read whatever sign they carry', () => {
  assert.deepEqual(parseAmount('₪350'), { amount: 350, sign: '₪' })
  assert.deepEqual(parseAmount('1,250.00 €'), { amount: 1250, sign: '€' })
  assert.deepEqual(parseAmount(' 350 '), { amount: 350, sign: null })
  assert.deepEqual(parseAmount('$-12.5'), { amount: -12.5, sign: '$' })
  assert.deepEqual(parseAmount(''), { amount: null, sign: null })
  assert.equal(MONEY_IN_TEXT.test('it cost ₪350 in the end'), true)
  assert.equal(MONEY_IN_TEXT.test('it cost 20 € in the end'), true)
  assert.equal(MONEY_IN_TEXT.test('350 followers'), false)
})

test('the person\'s own language wins, and listeners hear every change', () => {
  setLocaleSettings({ ...JERUSALEM, language: 'he' })
  assert.equal(lang(), 'he')
  setPersonLanguage('en-US')
  assert.equal(lang(), 'en')
  assert.equal(dir(), 'ltr')
  setPersonLanguage(null)
  assert.equal(lang(), 'he')
  const heard = []
  const stop = subscribeLocale(s => heard.push(s.timezone))
  setLocaleSettings(NEW_YORK)
  stop()
  setLocaleSettings(JERUSALEM)
  assert.deepEqual(heard, ['America/New_York'])
  resetLocale()
  assert.equal(zone(), 'UTC')
  assert.equal(currency(), 'USD')
})

test('a Friday week starts on day five', () => {
  setLocaleSettings({ ...NEW_YORK, week_start: 'friday' })
  assert.equal(weekStartDay(), 5)
})

test('a business day across midnight has no zone suffix', () => {
  setLocaleSettings({ ...NEW_YORK, timezone: 'Pacific/Kiritimati' })
  assert.equal(formatDateTime('2026-12-14T10:00:00Z'), 'Dec 15, 2026, 00:00')
})

test('country formatter rejects a valid display-name code absent from the product list', async () => {
  const { countryName } = await import('./format.js')
  assert.equal(countryName('DE', 'en', ['DE']), 'Germany')
  assert.equal(countryName('US', 'en', ['DE']), '')
  setLocaleSettings({ ...NEW_YORK, country: 'US', country_codes: ['DE'] })
  assert.equal(countryName('US', 'en'), '')
})
