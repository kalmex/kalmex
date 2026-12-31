// The shell's rules, without a browser: formats per country, where to go after logging in, what each
// sign-in error means, the workspace made at sign-up, and the test languages.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createFormats, localesFor } from './i18n/format.js'
import { regionFor, guessCountry, COUNTRY_CODES } from './workspace/regions.js'
import { safeNext, loginPathFor } from './routes/returnTo.js'
import { toAuthError, AUTH_ERRORS } from './auth/authErrors.js'
import { workspaceShape } from './workspace/workspaceClient.js'
import { pseudoLong, pseudoRtl, isMarked, mapCatalog } from './i18n/pseudo.js'
import { pillState } from '../hud/activity.js'

// without the direction marks and narrow spaces Intl puts around numbers
const plain = (s) => String(s).replace(/[\u200e\u200f\u061c]/g, '').replace(/[\u00a0\u202f]/g, ' ').trim()
const DAY = new Date(Date.UTC(2026, 9, 22, 13, 6))

test('dates, numbers and money follow the country: US, Germany, Israel (3 of 3)', () => {
  const expect = {
    US: { date: '10/22/2026', number: '1,234,567.89', money: '$1,234.50', time: '1:06 PM' },
    DE: { date: '22.10.2026', number: '1.234.567,89', money: '1.234,50 €', time: '13:06' },
    IL: { date: '22.10.2026', number: '1,234,567.89', money: '1,234.50 ₪', time: '13:06' }
  }
  for (const [country, want] of Object.entries(expect)) {
    const f = createFormats({ language: 'en', country, timeZone: 'UTC' })
    assert.equal(plain(f.date(DAY)), want.date, `${country} date`)
    assert.equal(plain(f.number(1234567.891, { maximumFractionDigits: 2 })), want.number, `${country} number`)
    assert.equal(plain(f.money(1234.5)), want.money, `${country} money`)
    assert.equal(plain(f.time(DAY)), want.time, `${country} clock`)
  }
})

test('the words around dates keep the person\'s language; numbers keep the country', () => {
  assert.deepEqual(localesFor('en', 'DE'), { region: regionFor('DE'), numbers: 'de-DE', words: 'en-DE' })
  assert.equal(localesFor('en-XA', 'DE').words, 'en')
  assert.equal(createFormats({ language: 'en', country: 'DE', countryCodes: ['DE'] }).countryName('DE'), 'Germany')
})

test('every country offered has a locale, a currency and a time zone that Intl knows', () => {
  for (const code of COUNTRY_CODES) {
    const r = regionFor(code)
    assert.ok(Intl.NumberFormat.supportedLocalesOf([r.locale]).length, r.locale)
    assert.doesNotThrow(() => new Intl.NumberFormat(r.locale, { style: 'currency', currency: r.currency }))
    assert.doesNotThrow(() => new Intl.DateTimeFormat('en', { timeZone: r.timeZone }))
  }
  assert.equal(regionFor('zz').country, 'US')
})

test('the country is guessed from the time zone first, then the browser language', () => {
  assert.equal(guessCountry({ timeZone: 'Asia/Jerusalem', languages: ['en-US'] }), 'IL')
  assert.equal(guessCountry({ timeZone: 'Europe/Berlin' }), 'DE')
  assert.equal(guessCountry({ timeZone: 'Etc/UTC', languages: ['de-AT', 'en'] }), 'AT')
  assert.equal(guessCountry({}), 'US')
})

test('after logging in: back to the page asked for, never another site or a sign-in page', () => {
  assert.equal(safeNext('/chat'), '/chat')
  assert.equal(safeNext('/chat?x=1#y'), '/chat?x=1#y')
  for (const bad of ['https://evil.example', '//evil.example', '/\\evil', 'chat', '', null, '/login', '/signup?x', '/reset/new', '/confirm']) {
    assert.equal(safeNext(bad), '/', String(bad))
  }
  assert.equal(loginPathFor({ pathname: '/chat', search: '?a=1' }), '/login?next=%2Fchat%3Fa%3D1')
  assert.equal(loginPathFor({ pathname: '/' }), '/login')
})

test('sign-in errors become plain codes, each with a sentence in the translation file', () => {
  const api = (code, status = 400, name = 'AuthApiError') => ({ name, status, code, message: code })
  assert.equal(toAuthError(api('invalid_credentials')).code, 'wrong_password')
  assert.equal(toAuthError(api('email_not_confirmed')).code, 'email_not_confirmed')
  assert.equal(toAuthError(api('otp_expired', 403)).code, 'link_expired')
  assert.equal(toAuthError(api('weak_password', 422, 'AuthWeakPasswordError')).code, 'weak_password')
  assert.equal(toAuthError(api('over_email_send_rate_limit', 429)).code, 'mail_limited')   // no mail can go out right now: the screen says so
  // the mail sender refused the address (Resend refuses example.com, for one): a mail problem, not "service down"
  for (const kind of ['confirmation', 'recovery', 'magic link']) {
    assert.equal(toAuthError({ name: 'AuthApiError', status: 500, code: 'unexpected_failure', message: `Error sending ${kind} email` }).code, 'mail_failed')
  }
  assert.equal(toAuthError({ name: 'AuthApiError', status: 500, code: 'unexpected_failure', message: 'Database error saving new user' }).code, 'service_down')
  assert.equal(toAuthError({ name: 'AuthRetryableFetchError', status: 0, message: 'Failed to fetch' }, { online: false }).code, 'offline')
  assert.equal(toAuthError({ name: 'AuthRetryableFetchError', status: 0, message: 'Failed to fetch' }, { online: true }).code, 'service_down')
  assert.equal(toAuthError({ name: 'AuthRetryableFetchError', status: 503, message: 'busy' }).code, 'service_down')
  assert.equal(toAuthError({ name: 'AuthSessionMissingError', message: 'x' }).code, 'session_missing')
  assert.equal(toAuthError(new Error('???')).code, 'unknown')
  assert.equal(toAuthError(null), null)
  for (const code of AUTH_ERRORS) assert.match(code, /^[a-z_]+$/)
})

test('the open business carries the country and language given at sign-up', () => {
  const user = { id: 'u1', email: 'dana@example.com', created_at: '2026-10-22T10:00:00Z',
    user_metadata: { full_name: 'Dana Levi', business_name: 'Levi Studio', country: 'DE', language: 'en' } }
  const ws = workspaceShape({ id: 'w1', name: 'Levi Studio', role: 'owner' }, user)
  assert.deepEqual({ id: ws.id, name: ws.name, role: ws.role, owner: ws.ownerName, country: ws.country, currency: ws.currency, locale: ws.locale, empty: ws.empty },
    { id: 'w1', name: 'Levi Studio', role: 'owner', owner: 'Dana Levi', country: 'DE', currency: 'EUR', locale: 'de-DE', empty: true })
  assert.equal(workspaceShape({ id: 'w2', name: '', role: 'member' }, user).name, 'Levi Studio')
  assert.equal(workspaceShape(null, user), null)
})

test('the marker test language is at least 30% longer, marked, and keeps placeholders', () => {
  for (const s of ['Log in', 'Create your Kalmex workspace', 'We sent a link to {{email}}. Open it to confirm your address.', 'More about {title}']) {
    const p = pseudoLong(s)
    assert.ok(p.length >= Math.ceil(s.length * 1.3), `${s} -> ${p}`)
    assert.ok(isMarked(p))
    for (const ph of s.match(/\{\{?\w+\}?\}/g) || []) assert.ok(p.includes(ph), `${ph} kept`)
  }
  assert.equal(pseudoLong(''), '')
  const r = pseudoRtl('Log in {{name}}')
  assert.ok(isMarked(r) && r.includes('{{name}}') && /[א-ת]/.test(r))
  assert.deepEqual(mapCatalog({ a: 'x', b: 1 }, () => 'y'), { a: 'y', b: 1 })
})

test('the state pill shows what Kalmex is doing (thinking only outside chat)', () => {
  assert.equal(pillState({ state: 'thinking' }, false), 'THINKING')
  assert.equal(pillState({ state: 'thinking' }, true), null)
  assert.equal(pillState({ state: 'idle' }, false), null)
})

test('the main screen, the chat and the command deck are three routes; the system check belongs to the screen landed on', async () => {
  const { readFileSync } = await import('node:fs')
  const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8')
  const app = read('./App.jsx'), deck = read('./deck/DeckScreen.jsx')
  assert.match(app, /<Route path="\/deck" element=\{<RequireAuth><WorkspaceGate><Workspace deck \/>/)
  // a computer: / and /chat are the same HudScreen (the orb stays mounted); a phone's / and /deck are the command deck
  assert.match(app, /if \(deck \|\| \(phone && !chat\)\) return <DeckScreen computer=\{!phone\} landing=\{phone && !deck\} \/>/)
  assert.match(app, /<HudScreen chat=\{chat\} \/>/)
  // the deck runs the automatic check only as a phone's landing screen, never over /deck
  assert.match(deck, /ready: landing,/)
})
