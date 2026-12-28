import en from './locales/en.json' with { type: 'json' }
import he from './locales/he.json' with { type: 'json' }

// The history screen's words (history.* keys of the words files). The legacy history helper keeps its
// interpolation syntax ({count}); a key with no sentence in the screen's language falls back to English.
const BY_LANGUAGE = { en, he }
export const historyLanguages = Object.keys(BY_LANGUAGE)
const t = (key, lang) => (BY_LANGUAGE[lang] || en)[key] ?? en[key]
export const historyText = (key, lang = 'en') => t(`history.${key}`, lang)
