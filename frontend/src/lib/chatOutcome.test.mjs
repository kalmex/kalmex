// Opening one chat has one outcome and one set of words.
//   1. chatOutcome: open (the head), in my trash, not found, or not known, from the one head read and my trash
//   2. one reader: no screen file reads a chat's head itself; every opener goes through lib/chatOutcome.js
//   3. one wording: every screen that opens a single chat draws a gone chat only with components/ChatOutcome.jsx, and
//      the outcome's words live only behind OUTCOME_WORDS (no screen says it in its own words)
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chatOutcome, restoreChat, chatHref, wantsChat, OUTCOME_WORDS } from './chatOutcome.js'

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..')

function backend({ head = 200, body = { id: 'c1', title: 'Plan' }, trash = [], trashFails = false, offline = false } = {}) {
  const sent = []
  return {
    sent,
    async request(path, init) {
      sent.push([init && init.method, path])
      if (offline) throw new Error('offline')
      return new Response('{}', { status: head === 200 ? 200 : 404 })      // the restore
    },
    // the shell's backend client: the answer's body, or it throws { status } (no status when the request failed)
    async json(path) {
      sent.push(['GET', path])
      if (offline) throw new TypeError('Failed to fetch')
      if (path === '/chats/trash') { if (trashFails) throw Object.assign(new Error('no trash'), { status: 503 }); return trash }
      if (head !== 200) throw Object.assign(new Error('refused'), { status: head })
      return typeof body === 'string' ? null : body
    },
  }
}

test('the outcome of opening a chat', async () => {
  let b = backend()
  assert.deepEqual(await chatOutcome(b, 'c1'), { state: 'open', head: { id: 'c1', title: 'Plan' } })
  assert.deepEqual(b.sent, [['GET', '/history/threads/c1']], 'an open chat reads only its head')
  assert.deepEqual(await chatOutcome(backend({ head: 404, body: { detail: 'Not found in this business' }, trash: [{ id: 'c1' }] }), 'c1'),
    { state: 'trashed' })
  assert.deepEqual(await chatOutcome(backend({ head: 404, trash: [{ id: 'c9' }] }), 'c1'), { state: 'not_found' })
  assert.deepEqual(await chatOutcome(backend({ head: 403, trash: [] }), 'c1'), { state: 'not_found' })
  assert.deepEqual(await chatOutcome(backend({ head: 404, trashFails: true }), 'c1'), { state: 'not_found' })
  for (const options of [{ head: 503 }, { body: 'not json' }, { offline: true }]) {
    const failed = backend(options)
    const outcome = await chatOutcome(failed, 'c1')
    assert.equal(outcome.state, 'failed')
    assert.ok(outcome.error instanceof Error)
    assert.deepEqual(failed.sent, Array(2).fill(['GET', '/history/threads/c1']))
  }
  assert.deepEqual(await chatOutcome(backend(), ''), { state: 'not_found' })
  b = backend()
  assert.equal(await restoreChat(b, 'c1'), true)
  assert.deepEqual(b.sent, [['POST', '/chats/c1/restore']])
  assert.equal(await restoreChat(backend({ head: 404 }), 'c1'), false)
  assert.equal(await restoreChat(backend({ offline: true }), 'c1'), false)
})

function sources(dir = SRC, out = []) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) { if (name !== 'node_modules') sources(path, out); continue }
    if (/\.(js|jsx|mjs)$/.test(name) && !/\.test\.mjs$|Fakes?\.mjs$/.test(name)) out.push(path)
  }
  return out
}
const rel = path => relative(SRC, path).replace(/\\/g, '/')
const read = path => readFileSync(join(SRC, path), 'utf8')

// every screen that opens one chat, and the module through which it asks
const OPENERS = { 'hud/chat2/ChatScreen.jsx': 'hud/chat2/useChatRuntime.js', 'components/history/HistoryScreen.jsx': 'lib/historyApi.js' }

test('one reader: no screen reads a chat head itself; every opener asks lib/chatOutcome.js', () => {
  const HEAD = /\/(history\/)?threads\/\$\{[^}]+\}[`'"]/
  const readers = sources().map(rel).filter(f => f !== 'lib/chatOutcome.js' && f !== 'lib/historyApi.js'
    && !f.startsWith('previews/') && HEAD.test(read(f)))
  assert.deepEqual(readers, [], 'a chat head read outside lib/chatOutcome.js')
  // History's API reads the head only through the outcome
  assert.doesNotMatch(read('lib/historyApi.js'), /json\(`\/threads\/\$\{id\(thread\)\}`\)/)
  for (const via of Object.values(OPENERS)) assert.match(read(via), /chatOutcome\(backend, /, `${via} opens a chat through chatOutcome`)
})

test('one wording: every opener draws a gone chat only with ChatOutcome, in the words of OUTCOME_WORDS', () => {
  for (const screen of Object.keys(OPENERS)) {
    const text = read(screen)
    assert.match(text, /import \{ ChatOutcome \} from '[^']*\/ChatOutcome\.jsx'/, `${screen} imports ChatOutcome`)
    assert.match(text, /<ChatOutcome outcome=\{/, `${screen} draws a gone chat with ChatOutcome`)
  }
  // the outcome's keys are named only by OUTCOME_WORDS; no screen names them or a word of its own for a gone chat
  const keys = Object.values(OUTCOME_WORDS)
  const named = sources().map(rel).filter(f => f !== 'lib/chatOutcome.js' && keys.some(k => read(f).includes(k)))
  assert.deepEqual(named, [], 'a screen names an outcome key itself')
  const en = JSON.parse(read('shell/i18n/locales/en.json'))
  for (const key of keys) assert.ok(en[key], `${key} is in en.json`)
  const words = [en[OUTCOME_WORDS.trashed], en[OUTCOME_WORDS.not_found]].map(w => w.toLowerCase().replace(/\.$/, ''))
  const locales = [['shell/i18n/locales/en.json', en], ['hud/chat2/locales/en.json', JSON.parse(read('hud/chat2/locales/en.json'))]]
  for (const [file, table] of locales) {
    for (const [key, value] of Object.entries(table)) {
      if (keys.includes(key)) continue
      const v = String(value).toLowerCase()
      const aboutChat = /\bchat\b/.test(v) && /\b(in the trash|no longer available|not found|was deleted|is gone)\b/.test(v)
      assert.ok(!aboutChat || words.includes(v.replace(/\.$/, '')),
        `${file} ${key} says a gone chat in its own words: "${value}"`)
    }
  }
  // the gone states are drawn by ChatOutcome alone: a screen draws no other line for them
  for (const screen of Object.keys(OPENERS)) {
    assert.doesNotMatch(read(screen), /state === ['"](trashed|not_found)['"][^\n]*(<Failure|<StatusLine|<Note|<Hint|\bt\(['"])/,
      `${screen} draws a gone chat in its own way`)
  }
})

// ------------------------------------------------------------------ every reader of a chat item, found
// The doors are the backend's own: every OBJECT_RULES entry of backend/services/auth.py whose table the chat trash's
// read policies cover, in the database's start file and the migrations after it. A web app file that names one of those paths
// with an id is a reader of a chat item; it is found here, never listed.
const REPO = join(SRC, '..', '..')
export function doorPrefixes() {
  const files = part => readdirSync(join(REPO, 'supabase', part)).filter(name => name.endsWith('.sql')).sort()
  const start = files('baseline').at(-1)                                // what stands in it is what is there; the files before it are history
  const policies = [['baseline', start], ...files('migrations').filter(name => name.slice(0, 14) > start.slice(0, 14)).map(name => ['migrations', name])]
    .map(([part, name]) => readFileSync(join(REPO, 'supabase', part, name), 'utf8')).join('\n')
  const covered = new Set([...policies.matchAll(/create policy chat_trash_select on public\.(\w+)/gi)].map(m => m[1]))
  assert.ok(covered.size >= 26, `${covered.size} tables with the chat trash's read policy`)
  const auth = readFileSync(join(REPO, 'backend', 'services', 'auth.py'), 'utf8')
  const rules = [...auth.matchAll(/\('([^']+)', '(\w+)', '(\w+)'\)/g)].filter(m => covered.has(m[3])).map(m => m[1])
  const out = new Set()
  for (const rule of rules) {
    const fixed = rule.split('{')[0]
    out.add(fixed)
    const tail = fixed.replace(/^\/[^/]+(?=\/)/, '')          // a client that adds the first part itself (History's)
    if (tail.split('/').filter(Boolean).length >= 1 && tail !== fixed) out.add(tail)
  }
  return [...out]
}
const escape = s => s.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')
export function readers(files = sources().map(rel), text = read) {
  const named = doorPrefixes().map(p => new RegExp('[`\'"]' + escape(p) + '(\\$\\{|[\'"]\\s*\\+)'))
  return files.filter(f => !f.startsWith('previews/') && named.some(re => re.test(text(f))))
}
// words a screen would show for a missing item (a client's words reach the person only through en.json keys, which
// the wording test above reads, so the key of a t() call is no such word; a screen file's own string is shown as it is)
const SAYS_MISSING = /['"`][^'"`\n]*(not[ _]?found|\bdeleted\b|no longer|is gone|does not exist|isn't available)[^'"`\n]*['"`]/i

export function readerProblems(files, text = read) {
  const problems = []
  for (const f of readers(files, text)) {
    if (f === 'lib/chatOutcome.js') continue
    const src = text(f)
    for (const line of src.split('\n')) {
      if (!/\.jsx$/.test(f) || /^\s*(\/\/|\*|\/\*)/.test(line)) continue
      if (SAYS_MISSING.test(line.replace(/\bt\(['"`][\w.]+['"`]/g, 't('))) problems.push(`${f}: says a missing chat item in its own words: ${line.trim().slice(0, 90)}`)
    }
    if (/[^\w.]404\b/.test(src.replace(/\/\/[^\n]*/g, '')) && !/import \{[^}]*\bisUnavailable\b[^}]*\} from '[^']*chatOutcome\.js'/.test(src)) {
      problems.push(`${f}: decides a chat item's 404 itself (lib/chatOutcome.js isUnavailable decides it)`)
    }
    if (f !== 'lib/historyApi.js' && /[`'"](\/history)?\/results\/(\$\{|['"]\s*\+)/.test(src)) {
      problems.push(`${f}: reads a Result by its id itself (lib/historyApi.js openResult is the one reader)`)
    }
  }
  // a screen that opens a Result draws a Result it cannot have with ChatOutcome
  for (const f of files) {
    if (f.startsWith('previews/') || !/\.jsx$/.test(f)) continue
    const src = text(f)
    if (/\.openResult\(/.test(src) && !/<ChatOutcome outcome=\{/.test(src)) problems.push(`${f}: opens a Result and draws its outcome itself`)
  }
  return problems
}

test('every reader of a chat item is found from the backend\'s rules and gives the one outcome', () => {
  const found = readers()
  assert.ok(found.length >= 8, found)          // 8 web app files on 27 Nov 2026; a new reader is found, never listed
  assert.ok(found.includes('lib/historyApi.js') && found.includes('hud/chat2/requestStream.js'), found)
  assert.deepEqual(readerProblems(sources().map(rel)), [])
})

test('plant: a new screen that reads a Result directly, in its own words, is found and refused', () => {
  const plant = 'hud/chat2/rows/PlantResult.jsx'
  const source = "export function Plant({ backend, id }) {\n  backend.json(`/history/results/${id}`).catch(() => 'This result was deleted')\n}\n"
  const files = [...sources().map(rel), plant]
  const problems = readerProblems(files, f => (f === plant ? source : read(f)))
  assert.ok(problems.some(p => p.startsWith(`${plant}: reads a Result by its id itself`)), problems)
  assert.ok(problems.some(p => p.startsWith(`${plant}: says a missing chat item in its own words`)), problems)
})

test('the deck chat link accepts only a chat id', () => {
  const id = '5c95a823-1722-4d5f-9c27-5e2952d52411'
  const url = new URL(chatHref(id), 'https://example.test')
  assert.equal(url.pathname, '/chat')
  assert.equal(wantsChat(url.search), id)
  for (const invalid of ['', 'businesses', 'connections', '../history', '<script>']) {
    assert.equal(wantsChat(new URL(chatHref(invalid), 'https://example.test').search), null)
  }
  assert.equal(wantsChat('?trash=1'), null)
})
