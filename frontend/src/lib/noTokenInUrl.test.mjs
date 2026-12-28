// SOURCE GUARD: no backend URL is ever built with the sign-in token in it, and no WebSocket is
// opened with a token in its URL. The backend refuses such requests (401 token_in_url), and a token
// in a URL leaks into logs, history and Referer headers. Scans every source file under src/
// (test files excluded); comments may mention the old pattern, code may not.
import { readFileSync, readdirSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

let failed = 0
const check = (label, condition) => {
  if (condition) console.log('PASS ' + label)
  else { failed += 1; console.log('FAIL ' + label) }
}

const SRC = fileURLToPath(new URL('..', import.meta.url))

function sourceFiles(dir) {
  const out = []
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === 'node_modules') continue
    const path = join(dir, entry.name)
    if (entry.isDirectory()) out.push(...sourceFiles(path))
    else if (/\.(jsx?|mjs|tsx?)$/.test(entry.name) && !/\.(test|browser)\.mjs$/.test(entry.name)) out.push(path)
  }
  return out
}

// Blank out comments (keeping line numbers). A "//" inside a string such as 'https://' follows a
// colon, so only "//" at the start of a line or after whitespace or code punctuation is a comment.
function withoutComments(text) {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, m => m.replace(/[^\n]/g, ' '))
    .replace(/(^|[\s;{}(),])\/\/[^\n]*/gm, (m, lead) => lead + ' '.repeat(m.length - lead.length))
}

const RULES = [
  ['a token query parameter', /[?&](?:token|access_token|refresh_token|id_token|jwt|apikey|api_key)=/],
  ['a token parameter appended after a separator', /['"`}](?:token|access_token|jwt)=/],
  ['a token put into URLSearchParams', /(?:searchParams\.(?:set|append)|URLSearchParams\()\s*\(?\s*\{?\s*['"]?(?:token|access_token|jwt)['"]?\s*[,:}]/],
  ['a WebSocket URL carrying a token', /new\s+WebSocket\s*\([^;\n]*token[^;\n]*\)/i],
  ['a beacon carrying a token', /sendBeacon\s*\([^;\n]*token/i],
]

export function violations(text) {
  const found = []
  const lines = withoutComments(text).split('\n')
  lines.forEach((line, i) => {
    for (const [what, re] of RULES) if (re.test(line)) found.push({ line: i + 1, what, code: line.trim().slice(0, 160) })
  })
  return found
}

// ── the scanner itself catches the old patterns (and ignores comments) ──
check('catches "?token=" in a template URL', violations('fetch(`${BACKEND}/background/jobs?token=${encodeURIComponent(token)}`)').length === 1)
check('catches "&token=" in the middle', violations('fetch(`${BACKEND}/x?a=1&token=${t}`)').length === 1)
check('catches a token appended after a separator', violations("fetch(`${BACKEND}${path}${join}token=${t}`)").length === 1)
check('catches a string-concatenated token', violations("const url = BACKEND + '/agent/settings?token=' + t").length === 1)
check('catches a WebSocket opened with a token', violations('const ws = new WebSocket(`${WS_URL}?token=${encodeURIComponent(t)}`)').length >= 1)
check('catches searchParams.set("token")', violations("u.searchParams.set('token', t)").length === 1)
check('ignores a comment about the old pattern', violations('// the server used to accept ?token= here\nconst a = 1').length === 0)
check('ignores a block comment about the old pattern', violations('/* was: /background/jobs?token=X */ fetch(url)').length === 0)
check('keeps "https://" strings intact while stripping comments', violations("const u = 'https://api.test/x?token=' + t").length === 1)
check('allows props named token', violations('<Panel token={token} /> ; authFetch(`${BACKEND}/background/jobs?view=a`)').length === 0)

// ── the real source tree ──
const files = sourceFiles(SRC)
check('the guard sees the source tree', files.length > 100)   // S111: the code diet left about 180 source files
let total = 0
for (const file of files) {
  const found = violations(readFileSync(file, 'utf8'))
  for (const v of found) {
    total++
    console.log(`  ${relative(SRC, file)}:${v.line} ${v.what}: ${v.code}`)
  }
}
check('no source file builds a backend URL with the token in it, or opens a socket with one', total === 0)

// Every backend socket goes through the subprotocol helper; only the helper itself may construct a WebSocket.
const SOCKET_HOMES = ['lib/backendSocket.js']
const direct = files.filter(f => /new\s+WebSocket\s*\(/.test(withoutComments(readFileSync(f, 'utf8'))))
  .map(f => relative(SRC, f).split('\\').join('/'))
check('WebSockets are opened only by the subprotocol helper',
  direct.every(f => SOCKET_HOMES.includes(f)))
if (!direct.every(f => SOCKET_HOMES.includes(f))) console.log('  opened elsewhere:', direct.filter(f => !SOCKET_HOMES.includes(f)).join(', '))

console.log(failed ? `\n${failed} failed` : '\nall passed')
if (failed) throw new Error(`${failed} checks failed`)
