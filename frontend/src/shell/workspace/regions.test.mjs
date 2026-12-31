// The location picker's data: every country, one zone per clock, old saved values, the detected place.
import test from 'node:test'
import assert from 'node:assert/strict'
import { COUNTRY_ZONES, REGIONS, countryZones, mainZone, pickerZone, resolvePlace, detectPlace, guessCountry, zoneLabel, currencyOf, browserHints } from './regions.js'
import { createModelsClient } from './modelsClient.js'

// true when two zones show the same time all year (now and in the other seasons)
function sameClock(a, b) {
  const at = (zone, d) => new Intl.DateTimeFormat('en-US', { timeZone: zone, timeZoneName: 'longOffset' }).formatToParts(d).find((p) => p.type === 'timeZoneName').value
  return [0, 91, 182, 273].every((days) => { const d = new Date(Date.now() + days * 86400000); return at(a, d) === at(b, d) })
}

test('a browser that cannot tell its zone (Etc/Unknown) leaves the place unset', context => {
  const Format = Intl.DateTimeFormat
  context.mock.method(Intl, 'DateTimeFormat', function(...args) {
    return args.length ? new Format(...args) : { resolvedOptions: () => ({ timeZone: 'Etc/Unknown' }) }
  })
  const hints = browserHints({ navigator: { languages: ['en-GB'] } })
  assert.equal(hints.timeZone, '')
  const place = detectPlace(hints)
  assert.deepEqual(place, { country: '', zone: '' })
})

test('a known zone without a product country keeps its own clock', () => {
  assert.deepEqual(detectPlace({ timeZone: 'Asia/Hebron', languages: ['en-US'] }), { country: '', zone: 'Asia/Hebron' })
  assert.deepEqual(resolvePlace('', 'Asia/Hebron'), { country: '', zone: 'Asia/Hebron' })
})

test('a country with several zones lists one per clock, a single-zone country one', () => {
  assert.deepEqual(countryZones('IL'), ['Asia/Jerusalem'])
  const us = countryZones('US')
  assert.ok(us.length > 1 && us.length < 10)
  for (const z of ['America/New_York', 'America/Los_Angeles']) assert.ok(us.includes(z), z)
  assert.ok(!us.includes('America/Detroit'))
})

test('a country starts with its main clock, not with the easternmost one of its list', () => {
  for (const [country, zone] of [['UA', 'Europe/Kyiv'], ['AU', 'Australia/Sydney'], ['CA', 'America/Toronto'], ['MX', 'America/Mexico_City'], ['BR', 'America/Sao_Paulo'],
    ['CL', 'America/Santiago'], ['ID', 'Asia/Jakarta'], ['NZ', 'Pacific/Auckland'], ['US', 'America/New_York'], ['PG', 'Pacific/Port_Moresby'], ['DE', 'Europe/Berlin']]) {
    assert.equal(mainZone(country), zone, country)
    assert.deepEqual(resolvePlace(country, ''), { country, zone })
  }
  for (const code of Object.keys(COUNTRY_ZONES)) assert.ok(countryZones(code).includes(mainZone(code)), code)
  for (const code of Object.keys(REGIONS)) assert.ok(sameClock(mainZone(code), REGIONS[code].timeZone), code)
  assert.equal(mainZone(''), '')
})

test('no disputed place stands under a country', () => {
  assert.deepEqual(countryZones('UA'), ['Europe/Kyiv'])
  // whose computer keeps that clock keeps it, and chooses the country
  assert.deepEqual(resolvePlace('UA', 'Europe/Simferopol'), { country: 'UA', zone: 'Europe/Simferopol' })
  assert.equal(detectPlace({ timeZone: 'Europe/Simferopol', languages: ['en-US'] }).zone, 'Europe/Simferopol')
})

test('a saved value loads into the new fields (country code + IANA zone, old spellings, folded zones)', () => {
  assert.deepEqual(resolvePlace('IL', 'Asia/Jerusalem'), { country: 'IL', zone: 'Asia/Jerusalem' })
  assert.equal(pickerZone('Asia/Tel_Aviv'), 'Asia/Jerusalem')
  assert.equal(pickerZone('America/Detroit'), 'America/New_York')
  assert.deepEqual(resolvePlace('', 'Asia/Tokyo'), { country: '', zone: 'Asia/Tokyo' })
  assert.deepEqual(resolvePlace('NP', ''), { country: 'NP', zone: 'Asia/Kathmandu' })
  assert.equal(resolvePlace('', 'UTC').country, '')
})

test('the place is detected from the browser zone, language region as the tiebreak', () => {
  assert.deepEqual(detectPlace({ timeZone: 'Asia/Jerusalem', languages: ['he-IL'] }), { country: 'IL', zone: 'Asia/Jerusalem' })
  assert.equal(detectPlace({ timeZone: 'America/Chicago', languages: ['en-US'] }).country, 'US')
  assert.equal(guessCountry({ timeZone: 'UTC', languages: ['de-AT'] }), 'AT')
})

test('zones are named in plain words', () => {
  assert.equal(zoneLabel('America/New_York', { lang: 'en', city: 'New York' }), 'New York (Eastern)')
  assert.equal(zoneLabel('America/Los_Angeles', { lang: 'en', city: 'Los Angeles' }), 'Los Angeles (Pacific)')
  assert.equal(zoneLabel('Asia/Jerusalem', { lang: 'en', city: 'Jerusalem', describe: false }), 'Jerusalem')
  assert.equal(currencyOf('IL'), 'ILS')
})

test('the HUD and composer read the one model setting (GET /models) without changing it', async () => {
  const { readFileSync } = await import('node:fs')
  const { buttonWords } = await import('./modelChoice.js')
  const views = JSON.parse(readFileSync(new URL('../../../test-fixtures/model-views.json', import.meta.url), 'utf8'))
  const calls = []
  const backend = { request: async (path, init) => { calls.push([path, init]); return new Response(JSON.stringify(views.owner)) } }
  const view = await createModelsClient({ backend }).view()
  const t = (k, o = {}) => `${k}${JSON.stringify(o)}`
  assert.deepEqual(buttonWords(t, view), { text: 'Claude Sonnet 5.5',
    aria: 'models.quick.aria{"model":"Claude Sonnet 5.5","jobModel":"Claude Sonnet 5.5"}' }, 'replies, and jobs on the same model until another one is picked')
  assert.deepEqual(buttonWords(t, views.measured).text, 'Claude Haiku 5.5', 'the chat pick is what the reply runs on')
  assert.ok(calls.every(([path, init]) => path === '/models' && (!init || !init.method)), 'read only')
})

test('all legacy zone spellings reported by the browser resolve to their geographic country', () => {
  const places = [
    ['Africa/Asmera', 'Africa/Asmara', 'ER'],
    ['America/Buenos_Aires', 'America/Argentina/Buenos_Aires', 'AR'],
    ['America/Catamarca', 'America/Argentina/Catamarca', 'AR'],
    ['America/Coral_Harbour', 'America/Atikokan', 'CA'],
    ['America/Cordoba', 'America/Argentina/Cordoba', 'AR'],
    ['America/Godthab', 'America/Nuuk', 'GL'],
    ['America/Indianapolis', 'America/Indiana/Indianapolis', 'US'],
    ['America/Jujuy', 'America/Argentina/Jujuy', 'AR'],
    ['America/Louisville', 'America/Kentucky/Louisville', 'US'],
    ['America/Mendoza', 'America/Argentina/Mendoza', 'AR'],
    ['Asia/Katmandu', 'Asia/Kathmandu', 'NP'],
    ['Asia/Rangoon', 'Asia/Yangon', 'MM'],
    ['Atlantic/Faeroe', 'Atlantic/Faroe', 'FO'],
    ['Pacific/Enderbury', 'Pacific/Kanton', 'KI'],
    ['Pacific/Ponape', 'Pacific/Pohnpei', 'FM'],
    ['Pacific/Truk', 'Pacific/Chuuk', 'FM'],
  ]
  for (const [timeZone, zone, country] of places) {
    assert.deepEqual(detectPlace({ timeZone }), { country, zone }, timeZone)
    assert.equal(guessCountry({ timeZone }), country, timeZone)
  }
})
