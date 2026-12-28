import { REGISTRY } from './registry.js'

// The please-update screen's words (update.* keys of the words files), read before the app's words system starts: the
// screen's own language, else English. Placeholders as in the words files ({{store}}).
const BY_LANGUAGE = Object.fromEntries(REGISTRY.map((l) => [l.code, l.messages]))
const t = (key, lang, vars = {}) => String(BY_LANGUAGE[lang]?.[key] ?? BY_LANGUAGE.en[key])
  .replace(/\{\{(\w+)\}\}/g, (m, k) => (vars[k] == null ? m : String(vars[k])))
export const updateText = (key, lang = 'en', vars = {}) => t(`update.${key}`, lang, vars)
