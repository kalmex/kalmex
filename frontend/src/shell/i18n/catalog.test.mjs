// Every word on screen comes from the translation file: every key the shell and the HUD ask for exists
// in locales/en.json, every key there is used, placeholders match, and no long dashes.
import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, extname } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const SRC = join(HERE, '..', '..')
// the chat column keeps its own words in its own file; registry.js merges it into English
const CHAT2_WORDS = join(HERE, '..', '..', 'hud', 'chat2', 'locales', 'en.json')
const en = { ...JSON.parse(readFileSync(join(HERE, 'locales', 'en.json'), 'utf8')),
  ...(existsSync(CHAT2_WORDS) ? JSON.parse(readFileSync(CHAT2_WORDS, 'utf8')) : {}) }

function files(dir, out = []) {
  for (const n of readdirSync(dir)) {
    const p = join(dir, n)
    if (statSync(p).isDirectory()) files(p, out)
    else if (['.js', '.jsx'].includes(extname(p)) && !/\.(test|spec)\./.test(n)) out.push(p)
  }
  return out
}
const sources = [...files(join(SRC, 'shell')), ...files(join(SRC, 'hud'))]
const code = sources.map((f) => readFileSync(f, 'utf8')).join('\n')

// literal keys: t('a.b'), t("a.b"); built keys: t(`auth.error.${code}`) and the like
const literal = new Set([...code.matchAll(/\bt\(\s*['"]([\w.]+)['"]/g)].map((m) => m[1]))
const prefixes = new Set([...code.matchAll(/\bt\(\s*`([\w.]+)\$\{/g)].map((m) => m[1]))
// keys chosen in code (a ternary, a notice handed to the next screen, a hint in a table): any quoted key
for (const m of code.matchAll(/['"]((?:app|auth|ws|hud|kit|deck)\.[\w.]+)['"]/g)) literal.add(m[1])
literal.delete('deck.reads')     // a live note of the record registry (backend/services/registry/stores.json), no words
// keys a translation call chooses between (t(on ? 'a.b' : 'a.c')) and built keys inside a choice (`a.b.${x}`)
for (const m of code.matchAll(/\bt\(([^()]*)\)/g)) {
  for (const k of m[1].matchAll(/['"]([\w]+\.[\w.]+)['"]/g)) literal.add(k[1])
  for (const k of m[1].matchAll(/`([\w]+\.[\w.]*)\$\{/g)) prefixes.add(k[1])
}
// refusal lines are named only at the shared selection (shell/backend/refusal.js): refusal(t, key), refusalOf(t, error,
// fallback, { codes, status }) and the code catalogue refusalKeys.json, in every folder (History uses it too)
const everywhere = [...sources, ...files(join(SRC, 'components')), ...files(join(SRC, 'lib'))].map((f) => readFileSync(f, 'utf8')).join('\n')
for (const m of everywhere.matchAll(/\brefusal(?:Of)?\((?:[^()]|\([^()]*\))*\)/g)) {
  for (const k of m[0].matchAll(/['"]([\w.]+\.[\w.]+)['"]/g)) literal.add(k[1])
  for (const k of m[0].matchAll(/`([\w.]+)\$\{/g)) prefixes.add(k[1])
}
for (const key of Object.values(JSON.parse(readFileSync(join(SRC, 'shell', 'backend', 'refusalKeys.json'), 'utf8')))) literal.add(key)

// The shared chat outcome reader supplies keys to both the outcome component and refusal selection.
for (const [, key] of everywhere.matchAll(/['"](chat\.outcome\.[\w.]+)['"]/g)) literal.add(key)

// The backend truth check reads this same English catalog when it appends a note to an answer.
const truth = readFileSync(join(SRC, '..', '..', 'backend', 'services', 'agent', 'evidence', 'ladder.py'), 'utf8')
for (const [, key] of truth.matchAll(/['"](chat\.note\.[\w.]+)['"]/g)) {
  if (key.endsWith('.')) prefixes.add(key)
  else literal.add(key)
}

test('no language file has a key twice: the second sentence would stand in the place of the first', () => {
  const twice = [...readdirSync(join(HERE, 'locales')).map((n) => join(HERE, 'locales', n)), CHAT2_WORDS].filter((f) => f.endsWith('.json') && existsSync(f)).flatMap((f) => {
    // every string of the file in its order; one with a colon after it is a key
    const keys = [...readFileSync(f, 'utf8').matchAll(/"((?:[^"\\]|\\.)*)"(\s*:)?/g)].filter((m) => m[2]).map((m) => m[1])
    return keys.filter((k, i) => keys.indexOf(k) !== i).map((k) => `${f}: ${k}`)
  })
  assert.deepEqual(twice, [])
})

const base = (k) => k.replace(/_(one|other|zero|two|few|many)$/, '')
test('every key the screens ask for is in the translation file', () => {
  const missing = [...literal].filter((k) => !(k in en) && !(`${k}_other` in en))
  assert.deepEqual(missing, [])
})

test('every key in the translation file is used (no dead words)', () => {
  const unused = Object.keys(en).filter((k) => !k.startsWith('kit.') &&
    !literal.has(base(k)) && ![...prefixes].some((p) => k.startsWith(p)))
  assert.deepEqual(unused, [])
})

test('built keys have their whole family: every sign-in error and every orb state has a sentence', async () => {
  const { AUTH_ERRORS } = await import('../auth/authErrors.js')
  for (const code of AUTH_ERRORS) assert.ok(`auth.error.${code}` in en, code)
  for (const s of ['standby', 'thinking', 'writing', 'waiting', 'done']) assert.ok(`hud.state.${s}` in en, s)
  for (const g of ['night', 'morning', 'afternoon', 'evening']) assert.ok(`hud.greeting.${g}` in en, g)
})

test('Settings connection names and groups: a word for every key of the server, and none for a key it does not have', () => {
  const connections = readFileSync(join(SRC, '..', '..', 'backend', 'services', 'connections.py'), 'utf8')
  const entries = [...connections.matchAll(/^\s+'([A-Z][A-Z0-9_]+)': Field\('([^']+)'/gm)]
  assert.ok(entries.length >= 5, 'the connection catalogue must be read')
  const worded = (prefix) => Object.keys(en).filter((k) => k.startsWith(prefix) && en[k].trim()).map((k) => k.slice(prefix.length)).sort()
  assert.deepEqual(worded('ws.settings.conn.'), entries.map(([, name]) => name).sort())
  assert.deepEqual(worded('ws.settings.connGroup.'), [...new Set(entries.map(([, , group]) => group))].sort())
  const settings = readFileSync(join(SRC, 'shell', 'workspace', 'SettingsWindows.jsx'), 'utf8')
  assert.equal(/\bitem\.label\b/.test(settings), false, 'Settings must translate names by key')
})

test('the kit\'s own words are all supplied, with the kit\'s placeholders', async () => {
  const { EN } = await import('@kalmex/ui')
  for (const [k, v] of Object.entries(EN)) {
    assert.ok(`kit.${k}` in en, `kit.${k}`)
    const want = (v.match(/\{\w+\}/g) || []).sort().join()
    assert.equal((en[`kit.${k}`].match(/\{\w+\}/g) || []).sort().join(), want, k)
  }
})

test('no long dashes in any sentence', () => {
  const long = new RegExp('[' + String.fromCharCode(0x2013, 0x2014) + ']')
  assert.deepEqual(Object.entries(en).filter(([, v]) => long.test(v)).map(([k]) => k), [])
})

test('no words written straight into the screens (text between tags must come from t())', () => {
  // JSX text nodes made of letters, outside comments and code
  const offenders = []
  for (const f of sources.filter((p) => p.endsWith('.jsx'))) {
    const src = readFileSync(f, 'utf8').replace(/\{\/\*[\s\S]*?\*\/\}/g, '').replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '')
    for (const m of src.matchAll(/>\s*([A-Za-z][A-Za-z ,.'!?:-]{2,})\s*</g)) offenders.push(`${f.split(/[\\/]/).slice(-2).join('/')}: ${m[1].trim()}`)
  }
  assert.deepEqual(offenders, [])
})

test('counted words are translated for every count in the test languages (every plural form is there)', async () => {
  const { default: i18next } = await import('i18next')
  const { mapCatalog, pseudoLong, pseudoRtl, withPluralForms, isMarked } = await import('./pseudo.js')
  const counted = [...new Set(Object.keys(en).filter((k) => /_other$/.test(k)).map(base))]
  assert.ok(counted.length > 0)
  for (const [lang, fn] of [['en-XA', pseudoLong], ['ar-XB', pseudoRtl]]) {
    const i = i18next.createInstance()
    await i.init({ lng: lang, fallbackLng: 'en', keySeparator: false, nsSeparator: false, interpolation: { escapeValue: false },
      resources: { en: { translation: en }, [lang]: { translation: withPluralForms(mapCatalog(en, fn), lang) } } })
    for (const key of counted) {
      for (const count of [0, 1, 2, 3, 11, 100]) assert.ok(isMarked(i.t(key, { count })), `${lang} ${key} count ${count}`)
    }
  }
})
