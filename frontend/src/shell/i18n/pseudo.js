// Test languages made from the English file, part of development and test builds only (main.jsx). ?lang= opens them:
//   en-XA  "marker" language: accented letters, 30% or more longer, wrapped in [[ ]]. Any text on screen
//          without the markers did not come from the words file.
//   ar-XB  right-to-left language: the same words in right-to-left letters, so the layout must mirror.
// Placeholders ({{name}}, {title}) and markup stay untouched.
import { testLanguages } from './testLanguages.js'

const ACCENTS = {
  a: 'à', b: 'ƀ', c: 'ç', d: 'ð', e: 'é', f: 'ƒ', g: 'ĝ', h: 'ĥ', i: 'î', j: 'ĵ', k: 'ķ', l: 'ļ', m: 'ɱ',
  n: 'ñ', o: 'ö', p: 'þ', q: 'ǫ', r: 'ŕ', s: 'š', t: 'ţ', u: 'û', v: 'ṽ', w: 'ŵ', x: 'ẋ', y: 'ý', z: 'ž',
  A: 'Å', B: 'Ɓ', C: 'Ç', D: 'Ð', E: 'É', F: 'Ƒ', G: 'Ĝ', H: 'Ĥ', I: 'Î', J: 'Ĵ', K: 'Ķ', L: 'Ļ', M: 'Ṁ',
  N: 'Ñ', O: 'Ö', P: 'Þ', Q: 'Ǫ', R: 'Ŕ', S: 'Š', T: 'Ţ', U: 'Û', V: 'Ṽ', W: 'Ŵ', X: 'Ẋ', Y: 'Ý', Z: 'Ž'
}
// Latin letters to Hebrew letters (a right-to-left script that every test browser can draw).
const RTL = {
  a: 'א', b: 'ב', c: 'ג', d: 'ד', e: 'ה', f: 'ו', g: 'ז', h: 'ח', i: 'ט', j: 'י', k: 'כ', l: 'ל', m: 'מ',
  n: 'נ', o: 'ס', p: 'ע', q: 'פ', r: 'צ', s: 'ק', t: 'ר', u: 'ש', v: 'ת', w: 'ך', x: 'ם', y: 'ן', z: 'ף'
}

export const MARK_OPEN = '[['
export const MARK_CLOSE = ']]'

// split into protected parts (placeholders, tags) and plain text
const PROTECT = /(\{\{[^}]*\}\}|\{[a-zA-Z_][\w]*\}|<[^>]+>|&[a-z]+;)/g

function mapText(s, table) {
  return s.split(PROTECT).map((part, i) => (i % 2 ? part : [...part].map((ch) => table[ch] || table[ch.toLowerCase()] || ch).join(''))).join('')
}

function visibleLength(s) {
  return s.split(PROTECT).reduce((n, part, i) => n + (i % 2 ? 0 : part.length), 0)
}

/** The marker language: accented, at least 30% longer (more for short strings), wrapped in [[ ]]. */
export function pseudoLong(s) {
  const text = String(s)
  if (!text.trim()) return text
  const len = visibleLength(text)
  const target = Math.ceil(len * (len <= 12 ? 1.6 : 1.35))
  const pad = Math.max(1, target - len - MARK_OPEN.length - MARK_CLOSE.length)
  // the padding is made of short words, so it wraps like real text instead of forming one unbreakable run
  const padding = '~'.repeat(Math.max(0, pad - 1)).replace(/(~{5})(?=~)/g, '$1 ')
  return `${MARK_OPEN}${mapText(text, ACCENTS)} ${padding}${MARK_CLOSE}`
}

/** The right-to-left test language: the same words in right-to-left letters, wrapped in [[ ]]. */
export function pseudoRtl(s) {
  const text = String(s)
  if (!text.trim()) return text
  return `${MARK_OPEN}${mapText(text, RTL)}${MARK_CLOSE}`
}

/** Apply a transform to every string of a flat catalog. */
export function mapCatalog(catalog, fn) {
  const out = {}
  for (const [k, v] of Object.entries(catalog)) out[k] = typeof v === 'string' ? fn(v) : v
  return out
}

/**
 * Every plural form a language needs. English files carry `_one` and `_other`; a language such as
 * Arabic also needs `_zero`, `_two`, `_few` and `_many`, or i18next falls back to English for those
 * counts. Missing forms are copied from `_other`.
 */
export function withPluralForms(catalog, lang) {
  let categories = ['one', 'other']
  try { categories = new Intl.PluralRules(lang).resolvedOptions().pluralCategories } catch { /* unknown language */ }
  const out = { ...catalog }
  for (const key of Object.keys(catalog)) {
    const m = key.match(/^(.*)_other$/)
    if (!m) continue
    for (const c of categories) if (!(`${m[1]}_${c}` in out)) out[`${m[1]}_${c}`] = catalog[key]
  }
  return out
}

/** True when a piece of on-screen text carries the test-language markers. */
export function isMarked(text) {
  return String(text).includes(MARK_OPEN) || String(text).includes(MARK_CLOSE)
}

/** Offer them. -> the one the address asks for (?lang=), kept in this browser so that it stays on the next page. */
export function offerTestLanguages() {
  for (const [code, words] of [['en-XA', pseudoLong], ['ar-XB', pseudoRtl]]) {
    testLanguages[code] = { words, catalog: (en) => withPluralForms(mapCatalog(en, words), code) }
  }
  const asked = new URLSearchParams(location.search).get('lang') || localStorage.getItem('kalmex.test.lang')
  if (!testLanguages[asked]) return undefined
  localStorage.setItem('kalmex.test.lang', asked)
  return asked
}
