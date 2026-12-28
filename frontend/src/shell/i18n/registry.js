// The language registry (feedback item 47): every language Kalmex knows, in one place. Each one has a
// code, its native name, a direction, a translation file and an enabled flag. Every language choice in the
// app (the shell's switch, the business's "language for customers and reports", the sign-in screens) lists
// only the enabled languages; with one enabled language it still shows, disabled, with the note "More
// languages coming soon" (LanguageChoice in shell/ui/pieces.jsx). A disabled language
// stays fully built (its sentences, its direction, the missing-key check) and still opens through ?lang=
// for the tests, so turning it on later is this one flag. Portuguese, Spanish and Hindi arrive the same way.
import en from './locales/en.json'
import chat2 from '../../hud/chat2/locales/en.json'
import fr from './locales/fr.json'
import he from './locales/he.json'

export const REGISTRY = Object.freeze([
  Object.freeze({ code: 'en', native: 'English', dir: 'ltr', enabled: true, messages: { ...en, ...chat2 } }),
  Object.freeze({ code: 'fr', native: 'Français', dir: 'ltr', enabled: false, messages: fr }),
  Object.freeze({ code: 'he', native: 'עברית', dir: 'rtl', enabled: false, messages: he })
])

/** The language everything starts in, and the fallback for a sentence another language lacks. */
export const DEFAULT_LANGUAGE = 'en'

/** Every registered language's code (enabled or not). */
export const LANGUAGE_CODES = Object.freeze(REGISTRY.map((l) => l.code))

/** The languages people can choose today. */
export function enabledLanguages() {
  return REGISTRY.filter((l) => l.enabled)
}

/** One language's entry, or undefined. A region tag (he-IL, en-US) finds its base language. */
export function languageOf(code) {
  const c = String(code || '').toLowerCase()
  return REGISTRY.find((l) => l.code === c) || REGISTRY.find((l) => l.code === c.split(/[-_]/)[0])
}

/** true when people may choose this language now. */
export function isEnabled(code) {
  const l = languageOf(code)
  return !!(l && l.enabled)
}

/** The translation resources for i18next: every registered language, enabled or not. */
export function resources() {
  return Object.fromEntries(REGISTRY.map((l) => [l.code, { translation: l.messages }]))
}
