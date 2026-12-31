// node src/lib/useBeforeDefine.test.mjs - a value read ABOVE its own `const` kills the page on load.
//
// 2026-09-18: the chat's file read `liveSpeaking` six lines above `const [liveSpeaking, ...] = useState()`.
// The build passes (it is legal syntax), every unit guard passes (none of them mounts the page),
// and the browser throws "Cannot access 'liveSpeaking' before initialization" on the first render:
// the crash screen, for every visitor. This guard reads every source file with the real parser and
// fails on any `const` / `let` that is READ earlier in the SAME function body than it is declared.
// A read inside a nested function (a callback, an effect) is fine - it runs later - and is skipped.
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createRequire } from 'node:module'

const require = createRequire(import.meta.url)
const { parse } = require('@babel/parser')
const traverse = require('@babel/traverse').default

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..')

export function findEarlyReads(code, name = 'file') {
  const ast = parse(code, { sourceType: 'module', plugins: ['jsx'], errorRecovery: true })
  const found = []
  traverse(ast, {
    Scopable(path) {
      for (const b of Object.values(path.scope.bindings)) {
        if (b.kind !== 'const' && b.kind !== 'let') continue
        const declFn = b.path.getFunctionParent()
        const declStart = b.path.node.start
        for (const ref of b.referencePaths) {
          if (!ref.isIdentifier() && !ref.isJSXIdentifier()) continue   // `export const x` lists the export statement as a reference
          if (ref.node.start >= declStart) continue
          if (ref.getFunctionParent() !== declFn) continue          // runs later, inside a callback
          found.push({ name: b.identifier.name, file: name, readLine: ref.node.loc.start.line, declLine: b.path.node.loc.start.line })
        }
      }
    },
  })
  return found
}

let pass = 0, fail = 0
const check = (l, c, extra = '') => { if (c) { pass++; console.log('PASS', l) } else { fail++; console.log('FAIL', l, extra) } }

// the guard can see the fault (the exact shape of the 2026-09-18 crash) and stays quiet on the legal shapes
const bad = `function Chat(){ const r = useRef(false); r.current = liveSpeaking; const [liveSpeaking, set] = useState(false); return null }`
const ok = `function Chat(){ const go = () => later; useEffect(() => { use(later) }, []); const later = 1; const [a] = useState(0); const b = a + 1; return b }`
check('it sees a value read above its own const in the same function body', findEarlyReads(bad).some((f) => f.name === 'liveSpeaking'))
check('a read inside a callback or an effect is not a fault (it runs later)', findEarlyReads(ok).length === 0)

const files = []
const walk = (d) => { for (const n of readdirSync(d)) { const p = join(d, n); if (statSync(p).isDirectory()) walk(p); else if (/\.(jsx|js)$/.test(n) && !/\.test\./.test(n)) files.push(p) } }
walk(SRC)
const all = []
let unread = 0
for (const f of files) {
  try { all.push(...findEarlyReads(readFileSync(f, 'utf8'), relative(SRC, f))) } catch (e) { unread++; console.log('could not read', relative(SRC, f), String(e.message).slice(0, 80)) }
}
check(`every source file could be read (${files.length} files)`, unread === 0)
check('no file reads a const / let above its own declaration in the same function body', all.length === 0,
  '\n  ' + all.map((f) => `${f.file}: "${f.name}" read on line ${f.readLine}, declared on line ${f.declLine}`).join('\n  '))

console.log(`\n${pass} passed, ${fail} failed`)
if (fail) throw new Error(`${fail} checks failed`)
