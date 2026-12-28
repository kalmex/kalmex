// Every word on screen comes from a translation file (locales/<language>.json), through i18next.
//
// Why i18next (decided 22 Oct 2026, S03): it is the most used translation library for React and plain
// JavaScript, so the HUD's non-React code, the kit's own words and the screens share one catalog; plural
// rules come from the browser's Intl.PluralRules for every language; i18next.dir() knows right-to-left
// languages; files are plain JSON that translators and tools (i18next-parser, Crowdin, Lokalise) read;
// and it is small (about 15 kB with react-i18next). Dates, numbers and money use Intl directly (format.js).
//
// Keys are flat ("auth.login.title"), placeholders are {{name}}. The kit's own words live under "kit.*" and
// keep the kit's {name} placeholders.

import i18next from 'i18next'
import { initReactI18next } from 'react-i18next'
import { testLocales } from '#test-locales'
import { DEFAULT_LANGUAGE, LANGUAGE_CODES, REGISTRY, enabledLanguages, isEnabled, languageOf, resources } from './registry.js'

export { REGISTRY, DEFAULT_LANGUAGE, enabledLanguages, isEnabled, languageOf }

/** Every registered language (registry.js): a disabled one still runs through ?lang= (the tests), but is
 *  not offered. Hebrew (right to left) since build S10: a key without a Hebrew sentence shows its English one.*/
export const LANGUAGES = LANGUAGE_CODES
/** Test languages (dev and test builds only): a longer marker language and a right-to-left one. */
export const TEST_LANGUAGES = Object.freeze(Object.keys(testLocales))
const STORE_KEY = 'kalmex.lang'

export function supportedLanguages(withTest) {
  return withTest ? [...LANGUAGES, ...TEST_LANGUAGES] : [...LANGUAGES]
}

/** Pick the language: ?lang= in the address (any registered language: the tests open a disabled one this
 *  way), then the saved choice (an enabled language only), then the default (feedback item 20: the phone's
 *  own language no longer decides). */
export function pickLanguage({ search = '', saved = '', withTest = false } = {}) {
  const fromUrl = new URLSearchParams(search).get('lang')
  const find = (c, enabledOnly) => {
    if (!c) return ''
    if (withTest && TEST_LANGUAGES.includes(c)) return c
    const l = languageOf(c)
    return l && (!enabledOnly || l.enabled) ? l.code : ''
  }
  return find(fromUrl, false) || find(saved, true) || DEFAULT_LANGUAGE
}

/** The language a signed-in person reads the app in: their own saved choice when it is enabled, else the
 *  business's language when it is enabled, else what is on now. An address with ?lang= wins over both. */
export function personLanguage({ person = '', business = '', current = DEFAULT_LANGUAGE, search = '' } = {}) {
  if (new URLSearchParams(search).get('lang')) return current
  // a disabled language is on only because ?lang= asked for it (a test): it stays
  if (!isEnabled(current)) return current
  for (const c of [person, business]) {
    const l = languageOf(c)
    if (l && l.enabled) return l.code
  }
  return current
}

function readSaved() { try { return localStorage.getItem(STORE_KEY) || '' } catch { return '' } }
export function saveLanguage(lang) { try { localStorage.setItem(STORE_KEY, lang) } catch { /* private mode */ } }

/** Start translations once, before the first render. Returns the i18next instance. */
export function initI18n({ withTest = false, language } = {}) {
  const all = resources()
  const en = all[DEFAULT_LANGUAGE].translation
  if (withTest) {
    for (const [code, locale] of Object.entries(testLocales)) all[code] = { translation: locale.catalog(en) }
  }
  const lng = language || pickLanguage({
    search: typeof location !== 'undefined' ? location.search : '',
    saved: readSaved(),
    withTest
  })
  if (typeof location !== 'undefined' && new URLSearchParams(location.search).get('lang') === lng) saveLanguage(lng)
  i18next.use(initReactI18next).init({
    resources: all,
    lng,
    fallbackLng: DEFAULT_LANGUAGE,
    supportedLngs: supportedLanguages(withTest),
    keySeparator: false,
    nsSeparator: false,
    interpolation: { escapeValue: false },
    returnNull: false,
    initImmediate: false,
    react: { useSuspense: false }
  })
  return i18next
}

/** "ltr" or "rtl" for a language (the test language ar-XB is right to left). */
export function directionOf(lang) {
  return i18next.dir(lang)
}

/** The kit's own words (window buttons, deck help, captions) from the catalog, in the kit's format. */
export function kitMessages(t) {
  const pack = {}
  for (const key of Object.keys(resources()[DEFAULT_LANGUAGE].translation)) if (key.startsWith('kit.')) pack[key.slice(4)] = t(key)
  return pack
}

export { i18next }
