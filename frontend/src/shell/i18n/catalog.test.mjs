// Every word on screen comes from the words files: every key a screen asks for exists in locales/en.json or in the chat's
// own file, every key there can be shown, placeholders match, and no long dashes.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const SRC = join(HERE, '..', '..')
const CHAT = join(SRC, 'hud', 'chat2', 'locales', 'en.json')
const en = { ...JSON.parse(readFileSync(join(HERE, 'locales', 'en.json'), 'utf8')), ...JSON.parse(readFileSync(CHAT, 'utf8')) }

const files = (dir, kind) => readdirSync(dir, { recursive: true }).map((name) => join(dir, name))
  .filter((file) => kind.test(file) && !/\.(test|spec)\.|[\\/](tests|locales|dev|__pycache__)[\\/]/.test(file))
const read = (list) => list.map((file) => readFileSync(file, 'utf8')).join('\n')
const sources = files(SRC, /\.jsx?$/)
const code = read(sources).replace(/^\s*(\/\/|\*|\/\*).*$/gm, '')
const REFUSALS = JSON.parse(readFileSync(join(SRC, 'shell', 'backend', 'refusalKeys.json'), 'utf8'))
const family = new RegExp(`^(${[...new Set(Object.keys(en).map((key) => key.split('.')[0]))].join('|')})\\.`)

/** The keys written whole, wherever they stand (a t() call, a choice between two, a table). */
const whole = new Set([...code.matchAll(/['"`]([A-Za-z]\w*(?:\.[\w:-]+)+)['"`]/g)].map((m) => m[1]).filter((key) => family.test(key)))
for (const key of Object.values(REFUSALS)) whole.add(key)
/** The keys built from a value, `auth.error.${code}` or 'auth.error.' + code, each as a pattern of its fixed parts. */
const built = [...code.matchAll(/`([A-Za-z]\w*\.[^`\s]*\$\{[^`]*)`|['"]([A-Za-z]\w*(?:\.\w+)*\.)['"]\s*\+/g)]
  .map((m) => m[2] || m[1].replace(/(?:\$\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}?)+/g, '\0')).filter((key) => family.test(key))
  .map((key) => new RegExp('^' + key.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replaceAll('\0', '(.+)') + (key.endsWith('.') ? '(.+)$' : '$')))

test('no words file has a key twice: the second sentence would stand in the place of the first', () => {
  for (const file of [join(HERE, 'locales', 'en.json'), CHAT]) {
    // every string of the file in its order; one with a colon after it is a key
    const keys = [...readFileSync(file, 'utf8').matchAll(/"((?:[^"\\]|\\.)*)"(\s*:)?/g)].filter((m) => m[2]).map((m) => m[1])
    assert.deepEqual(keys.filter((key, n) => keys.indexOf(key) !== n), [])
  }
})

/** Reasons that only the receipts of an earlier version hold: the Action log still shows them (backend/tests/test_receipt_told_to_person.py). */
const EARLIER_REASONS = ['already_running', 'clash', 'missing_details', 'not_supported', 'unknown_recipient']

const base = (key) => key.replace(/_(one|other|zero|two|few|many)$/, '')

/** What stands in the brackets of every t() call: what a screen asks the words files for, whatever its first word is. */
const calls = [...code.matchAll(/\bt\(((?:[^()]|\((?:[^()]|\([^()]*\))*\))*)\)/g)].map((m) => m[1])
test('a key whose whole family is in no words file is missed too', () => {
  const written = calls.flatMap((call) => [...call.matchAll(/(?<![\w$.]\s*[=!]==?\s*)['"]([a-z]\w*(?:\.\w+)+)['"]/g)].map((m) => m[1]))
  assert.ok(written.length > 1000)
  assert.deepEqual([...new Set(written)].filter((key) => !(key in en) && !(`${key}_other` in en)), [])
  const made = calls.flatMap((call) => [...call.matchAll(/`([a-z]\w*\.[^`\s]*\$\{[^`]*)`|['"]([a-z]\w*(?:\.\w+)*\.)['"]\s*\+/g)].map((m) => (m[2] || m[1].split('${')[0])))
  assert.ok(made.length > 50)
  assert.deepEqual([...new Set(made)].filter((start) => !Object.keys(en).some((key) => key.startsWith(start))), [])
})

test('every key the screens ask for is in the words files', () => {
  const asked = [...whole].filter((key) => new RegExp(`\\bt\\((?:[^()]|\\([^()]*\\))*['"]${key.replaceAll('.', '\\.')}['"]`).test(code) || Object.values(REFUSALS).includes(key))
  assert.deepEqual(asked.filter((key) => !(key in en) && !(`${key}_other` in en)), [])
})

// the values a built key is made of stand in the page or in what the server sends
const values = new Set([...(code + read(files(join(SRC, '..', '..', 'backend'), /\.(py|json)$/))).matchAll(/[\w-]+/g)].map((m) => m[0]))
for (const reason of EARLIER_REASONS) values.add(reason)

test('every refusal code with a sentence is one the server or the page gives', () => {
  // key_ stands before the reason a stored key was refused; auth: and connection: before a code with a sentence of its own there
  const given = (code) => values.has(code) || values.has(code.replace(/^(key_|auth:|connection:)/, ''))
  assert.deepEqual(Object.keys(REFUSALS).filter((code) => !given(code)), [])
})

test('every key in the words files can be shown: no dead words', () => {
  const known = (part) => part.split(/[.:/ ]/).every((word) => values.has(word) || word.split(/(?=[A-Z][a-z])/).every((piece) => values.has(piece)))
  const unused = Object.keys(en).filter((key) => !key.startsWith('kit.') && !whole.has(key) && !whole.has(base(key)) &&
    !built.some((pattern) => (base(key).match(pattern) || key.match(pattern))?.slice(1).every(known)))
  assert.deepEqual(unused, [])
})

test('built keys have their whole family: every sign-in error and every orb state has a sentence', () => {
  // authErrors.js turns every error into one of its codes; the sign-in client adds its own (not set up, locked)
  const [turned, client] = ['authErrors.js', 'authClient.js'].map((name) => readFileSync(join(SRC, 'shell', 'auth', name), 'utf8'))
  const said = [...turned.matchAll(/(?:code: |\? |: )'([a-z_]+)'(?=[,} ])/g), ...turned.matchAll(/^ {2}[a-z_]+: '([a-z_]+)'/gm)].map((m) => m[1])
  assert.ok(said.length >= 20)
  for (const code of said) assert.ok(`auth.error.${code}` in en, code)
  for (const key of Object.keys(en).filter((key) => key.startsWith('auth.error.'))) {
    const code = key.slice('auth.error.'.length)
    assert.ok(said.includes(code) || client.includes(`code: '${code}'`), `no sign-in step says ${code}`)
  }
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

test('the kit\'s own words are all supplied, with the kit\'s placeholders, and the kit says every one of them', async () => {
  const { EN } = await import('@kalmex/ui')
  assert.deepEqual(Object.keys(en).filter((key) => key.startsWith('kit.')).sort(), Object.keys(EN).map((key) => `kit.${key}`).sort())
  const kit = read(files(join(SRC, '..', '..', 'packages', 'kalmex-ui', 'src'), /\.jsx?$/).filter((file) => !file.endsWith('i18n.js')))
  for (const [k, v] of Object.entries(EN)) {
    assert.ok(kit.includes(`"${k}"`) || kit.includes(`'${k}'`), `no part of the kit says ${k}`)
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
