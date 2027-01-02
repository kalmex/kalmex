// The business's settings in the shell: the requests go through the shell's backend
// client, and once they are loaded the shell's clock, dates and money follow the business, not the browser.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createSettingsClient, loadLocale, startSettings } from './settingsClient.js'
import { businessFormats, createFormats, formatsFor } from '../i18n/format.js'
import { pseudoLong } from '../i18n/pseudo.js'
import { testLanguages } from '../i18n/testLanguages.js'
import { localeSettings, resetLocale } from '../../lib/format.js'

// without the direction marks and narrow spaces Intl puts around numbers
const plain = (s) => String(s).replace(/[\u200e\u200f\u061c]/g, '').replace(/[\u00a0\u202f]/g, ' ').trim()

function fakeBackend(answers = {}) {
  const calls = []
  return {
    calls,
    async json(path, init = {}) {
      calls.push({ path, method: init.method || 'GET', workspace: init.workspace !== false, body: init.body ? JSON.parse(init.body) : null })
      const answer = answers[`${init.method || 'GET'} ${path}`]
      if (answer instanceof Error) throw answer
      return answer
    }
  }
}

test('every settings request goes through the backend client: business routes name the business, preferences do not', async () => {
  const backend = fakeBackend()
  const c = createSettingsClient({ backend })
  await c.settings()
  await c.saveSettings({ timezone: 'America/New_York' })
  await c.connections()
  await c.saveConnections({ TWILIO_AUTH_TOKEN: 'x' })
  await c.removeConnection('TWILIO_AUTH_TOKEN')
  await c.preferences()
  await c.savePreferences({ layout: {} })
  assert.deepEqual(backend.calls.map((x) => `${x.method} ${x.path} ${x.workspace ? 'business' : 'person'}`), [
    'GET /workspace/settings business', 'PUT /workspace/settings business', 'GET /workspace/connections business',
    'PUT /workspace/connections business', 'DELETE /workspace/connections/TWILIO_AUTH_TOKEN business',
    'GET /me/preferences person', 'PUT /me/preferences person'])
  assert.deepEqual(backend.calls[3].body, { values: { TWILIO_AUTH_TOKEN: 'x' } })
})

test('the loaded settings drive the clock, the date line, the hour and money (New York, US dollars)', async () => {
  resetLocale()
  const backend = fakeBackend({ 'GET /workspace/settings': { settings: { timezone: 'America/New_York', currency: 'USD', week_start: 'sunday' } } })
  const view = await loadLocale(createSettingsClient({ backend }))
  assert.equal(view.settings.timezone, 'America/New_York')
  assert.equal(localeSettings().timezone, 'America/New_York')
  // half past two in the morning in UTC is still the evening before in New York
  const at = new Date('2026-10-31T02:30:00Z')
  const f = businessFormats({ language: 'en', settings: { ...localeSettings(), country: 'US' }, country: 'IL' })
  assert.equal(f.business, true)
  assert.equal(plain(f.time(at)), '10:30 PM')          // the HUD's look for a US business: its 12-hour clock
  assert.equal(plain(f.weekdayDate(at)), 'Fri, Oct 30')
  assert.equal(f.hour(at), 22)
  assert.equal(plain(f.money(1234.5)), '$1,234.50')
  assert.equal(plain(f.date(at)), '10/30/2026')
  assert.equal(f.currency, 'USD')
  // a German business keeps its country's conventions, in its own zone and currency
  const de = businessFormats({ language: 'en', settings: { timezone: 'Europe/Berlin', currency: 'EUR', country: 'DE' } })
  assert.equal(plain(de.time(at)), '03:30')
  assert.equal(plain(de.money(1234.5)), '1.234,50 €')
  // without the business's settings the shell keeps the sign-up country in the browser's zone (here Kolkata)
  const browser = createFormats({ language: 'en', country: 'IL', timeZone: 'Asia/Kolkata' })
  assert.equal(plain(browser.time(at)), '08:00')
  assert.equal(browser.hour(at), 8)
  // a test language marks the words of the date line
  testLanguages['en-XA'] = { words: pseudoLong }
  assert.notEqual(businessFormats({ language: 'en-XA', settings: { timezone: 'America/New_York', currency: 'USD', country: 'US' } }).weekdayDate(at), f.weekdayDate(at))
  resetLocale()
})

test('a settings load that fails leaves the formats as they were and never throws', async () => {
  resetLocale()
  const backend = fakeBackend({ 'GET /workspace/settings': Object.assign(new Error('offline'), { status: 0 }) })
  assert.equal(await loadLocale(createSettingsClient({ backend })), null)
  assert.equal(localeSettings().timezone, 'UTC')
})

test('a new business starts in the browser zone with the sign-up country and its currency', () => {
  const start = startSettings({ country: 'US', currency: 'USD' })
  assert.equal(start.country, 'US')
  assert.equal(start.currency, 'USD')
  assert.ok(start.timezone && typeof start.timezone === 'string')
  assert.deepEqual(Object.keys(startSettings(null)).filter((k) => k !== 'timezone'), [])
})

test('a zone the browser cannot resolve is not sent; the country and currency still are', () => {
  for (const zone of ['Etc/Unknown', '', 'Not/AZone', null]) {
    const start = startSettings({ country: 'GB', currency: 'GBP' }, zone)
    assert.equal('timezone' in start, false, `sent ${zone}`)
    assert.equal(start.country, 'GB')
    assert.equal(start.currency, 'GBP')
  }
  assert.equal(startSettings(null, 'Europe/London').timezone, 'Europe/London')
})

test('a Region save retries a conflict once and leaves validation errors to the form', async () => {
  const calls = []
  const changes = { country: 'IN', timezone: 'Asia/Kolkata' }
  const answers = [409, 200, 422]
  const c = createSettingsClient({ backend: { async json(path, request) {
    calls.push([path, JSON.parse(request.body)])
    const status = answers.shift()
    if (status !== 200) throw Object.assign(new Error('save refused'), { status })
    return { settings: changes }
  } } })
  assert.deepEqual(await c.saveRegionSettings(changes), { settings: changes })
  await assert.rejects(c.saveRegionSettings(changes), { status: 422 })
  assert.deepEqual(calls, Array.from({ length: 3 }, () => ['/workspace/settings', changes]))
})

test('formatsFor uses the business\'s own settings once they are loaded, never those of another business', () => {
  const at = '2026-11-19T21:30:00Z'
  const workspace = { id: 'ws1', country: 'US' }
  const settings = { country: 'IL', timezone: 'Asia/Jerusalem', currency: 'ILS' }
  const loaded = formatsFor({ language: 'en', workspace, locale: settings, localeFor: 'ws1' })
  assert.equal(loaded.time(at), businessFormats({ language: 'en', settings, country: 'IL' }).time(at))
  assert.equal(loaded.currency, 'ILS')
  assert.equal(formatsFor({ language: 'en', workspace, locale: settings, localeFor: 'another' }).country, 'US')
})
