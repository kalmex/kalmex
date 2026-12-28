// Verify the retained right-to-left translation catalog and its fallback during the English-only rollout.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { WAITING_FOR_THE_LANGUAGE_SYSTEM } from './englishOnly.js'

const HERE = dirname(fileURLToPath(import.meta.url))
const read = (name) => JSON.parse(readFileSync(join(HERE, 'locales', name), 'utf8'))
const en = read('en.json')
const he = read('he.json')
const holes = (s) => (String(s).match(/\{\{?\w+\}?\}/g) || []).sort().join()
const base = (k) => k.replace(/_(one|two|other)$/, '')

test('translations of current keys keep their English placeholders', () => {
  const wrong = Object.keys(he).filter((key) => {
    const english = en[key] ?? (key.endsWith('_two') ? en[`${base(key)}_other`] : undefined)
    return english !== undefined && holes(he[key]) !== holes(english)
  })
  assert.deepEqual(wrong, [])
})

test('no long dashes in any Hebrew sentence', () => {
  const long = new RegExp('[' + String.fromCharCode(0x2013, 0x2014) + ']')
  assert.deepEqual(Object.entries(he).filter(([, v]) => long.test(v)).map(([k]) => k), [])
})

test('the right-to-left catalog is disabled and missing translations use English', async () => {
  // index.js imports the JSON files the bundler's way, so the list is read from its source here
  const source = readFileSync(join(HERE, 'registry.js'), 'utf8')
  assert.match(source, /code: 'he', native: '[^']+', dir: 'rtl', enabled: false, messages: he/)
  // English is the shell's words plus the chat column's own file (B5 P4A-SPEC 1, D18)
  assert.match(source, /code: 'en', native: 'English', dir: 'ltr', enabled: true, messages: \{ \.\.\.en, \.\.\.chat2 \}/)
  const { default: i18next } = await import('i18next')
  const i = i18next.createInstance()
  await i.init({ lng: 'he', fallbackLng: 'en', keySeparator: false, nsSeparator: false, interpolation: { escapeValue: false },
    resources: { en: { translation: en }, he: { translation: he } } })
  assert.equal(i.dir('he'), 'rtl')
  assert.equal(i.t('ws.ai.job.writing'), he['ws.ai.job.writing'])
  assert.equal(i.t('hud.work.title', { count: 2 }), '2 הושלמו')
  const untranslated = WAITING_FOR_THE_LANGUAGE_SYSTEM.find((key) => en[key] && !Object.hasOwn(he, key))
  assert.ok(untranslated)
  assert.equal(i.t(untranslated), en[untranslated])
})

// English-only keys waiting for the language system (englishOnly.js, the owner's rule of 13 Nov 2026)

test('the English-only keys waiting for the language system are real, untranslated keys', () => {
  assert.deepEqual(WAITING_FOR_THE_LANGUAGE_SYSTEM.filter((k) => typeof en[k] !== 'string' || !en[k].trim()), [])
  assert.deepEqual(WAITING_FOR_THE_LANGUAGE_SYSTEM.filter((k) => k in he), [])
  assert.equal(new Set(WAITING_FOR_THE_LANGUAGE_SYSTEM).size, WAITING_FOR_THE_LANGUAGE_SYSTEM.length)
  console.log(`English only, waiting for the language system: ${WAITING_FOR_THE_LANGUAGE_SYSTEM.join(', ')}`)
})
