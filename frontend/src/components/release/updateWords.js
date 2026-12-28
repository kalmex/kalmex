// The please-update screen's words and direction, in the person's language: the app's
// language setting (data-kalmex-lang on <html>), else the browser's languages.
// Every language of the registry (shell/i18n/registry.js); any other language gets English, left to right. Pure:
// unit tested on its own.

import { REGISTRY } from '../../shell/i18n/registry.js'
import { updateText as t } from '../../shell/i18n/update.js'

// The words live in the words files (update.* keys, shell/i18n/update.js); the direction is the language registry's.
const WORDS = Object.fromEntries(REGISTRY.filter(l => l.messages['update.title']).map((l) => [l.code, l]))

export const LANGUAGES = Object.keys(WORDS)

// 'he-IL' -> 'he'; the first supported one of the candidates, else 'en'.
export function pickLanguage(candidates = []) {
  for (const c of candidates) {
    const base = String(c || '').trim().toLowerCase().split(/[-_]/)[0]
    if (base === 'iw') return 'he'                // the old code some systems still send for Hebrew
    if (WORDS[base]) return base
  }
  return 'en'
}

// What the person chose and what the browser says, in order: the app's language setting (it writes
// data-kalmex-lang on <html> when the person picks a language), then the browser's languages, then the page's
// own lang (a fixed default in index.html).
export function languageCandidates(doc = globalThis.document, nav = globalThis.navigator) {
  const out = []
  try { const chosen = doc?.documentElement?.getAttribute?.('data-kalmex-lang'); if (chosen) out.push(chosen) } catch { /* no page */ }
  try { for (const l of nav?.languages || []) out.push(l) } catch { /* no browser */ }
  try { if (nav?.language) out.push(nav.language) } catch { /* no browser */ }
  try { if (doc?.documentElement?.lang) out.push(doc.documentElement.lang) } catch { /* no page */ }
  return out
}

// The screen's words for the server's answer. The server's title and message (`served`) are shown when they are in
// the screen's language (the server answers in the language the app asked for), else the local words.
export function updateWords(answer = {}, lang = 'en') {
  const code = WORDS[lang] ? lang : 'en'
  const platform = answer.platform || 'web'
  const web = platform === 'web'
  const serverSpeaks = answer.lang ? answer.lang === code : code === 'en'
  const store = ['ios', 'android'].includes(platform) ? platform : 'ios'
  return {
    lang: code,
    dir: WORDS[code].dir,
    label: t('label', code),
    chip: t('chip', code),
    title: t('title', code),
    message: web ? t('web', code) : t('app', code, { store: t(`store.${store}`, code) }),
    // the release's own title and message, set with the release (in the screen's language), drawn as its data
    served: { title: (serverSpeaks && answer.title) || '', message: (serverSpeaks && answer.message) || '' },
    action: web ? t('actionWeb', code) : t('actionApp', code),
    versions: answer.minimum_version ? t('versions', code, { have: answer.version || t('unknown', code), need: answer.minimum_version }) : '',
  }
}
