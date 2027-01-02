// Every word on screen comes from a words file (locales/en.json, the chat's own beside it) through i18next.
// Why i18next: it is the most used translation library for React and plain JavaScript, so the HUD's non-React code, the
// kit's own words and the screens share one catalog; plural rules come from the browser's Intl.PluralRules; the files are
// plain JSON; and it is small (about 15 kB with react-i18next). Dates, numbers and money use Intl directly (format.js).
// Keys are flat ("auth.login.title"), placeholders are {{name}}. The kit's own words live under "kit.*" and
// keep the kit's {name} placeholders.
import i18next from 'i18next'
import { initReactI18next } from 'react-i18next'
import shell from './locales/en.json'
import chat from '../../hud/chat2/locales/en.json'
import { testLanguages } from './testLanguages.js'

const ENGLISH = { ...shell, ...chat }

/** Start the words once, before the first render. Returns the i18next instance. */
export function initI18n({ language = 'en' } = {}) {
  const resources = { en: { translation: ENGLISH } }
  for (const [code, { catalog }] of Object.entries(testLanguages)) resources[code] = { translation: catalog(ENGLISH) }
  i18next.use(initReactI18next).init({
    resources,
    lng: language,
    fallbackLng: 'en',
    supportedLngs: Object.keys(resources),
    keySeparator: false,
    nsSeparator: false,
    interpolation: { escapeValue: false },
    returnNull: false,
    initImmediate: false,
    react: { useSuspense: false }
  })
  return i18next
}

/** The kit's own words (window buttons, the field's eye) from the catalog, in the kit's format. */
export function kitMessages(t) {
  const pack = {}
  for (const key of Object.keys(ENGLISH)) if (key.startsWith('kit.')) pack[key.slice(4)] = t(key)
  return pack
}

export { i18next }
