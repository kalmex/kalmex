// node src/lib/sendSteps.test.mjs - a callback must survive the arguments its caller REALLY passes.
//
// 2026-09-18: the chat's file had `function handleVoiceSend(text, { trusted = false } = {})` and handed it
// to the chat panel as `onSend`. The panel calls `onSend(text, frame)` and `frame` is null when no
// picture is attached. A default value only covers `undefined`; destructuring null THROWS before
// the first line of the function. Every sentence spoken with the chat closed vanished, the build
// and every guard passed, and only the owner's numbered trace (it stopped between steps 4 and 5)
// showed where.
//
// The rule: a function handed to a component as an `on...` callback must not destructure any
// parameter after the first in its signature - the caller owns those arguments and may pass null.
// Read the value inside the body instead (`opts && opts.trusted`).
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createRequire } from 'node:module'

const require = createRequire(import.meta.url)
const { parse } = require('@babel/parser')
const traverse = require('@babel/traverse').default

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..')

const isPattern = (p) => !!p && (p.type === 'ObjectPattern' || p.type === 'ArrayPattern'
  || (p.type === 'AssignmentPattern' && (p.left.type === 'ObjectPattern' || p.left.type === 'ArrayPattern')))

export function findNullUnsafeCallbacks(code) {
  const ast = parse(code, { sourceType: 'module', plugins: ['jsx'], errorRecovery: true })
  const found = []
  const seen = new Set()
  traverse(ast, {
    JSXAttribute(path) {
      const n = path.node.name && path.node.name.name
      if (typeof n !== 'string' || !/^on[A-Z]/.test(n)) return
      const v = path.get('value')
      if (!v.isJSXExpressionContainer()) return
      // every identifier handed over directly: `onSend={a}` and `onSend={open ? a : b}`
      const ids = []
      const walk = (p) => {
        if (p.isIdentifier()) ids.push(p)
        else if (p.isConditionalExpression()) { walk(p.get('consequent')); walk(p.get('alternate')) }
        else if (p.isLogicalExpression()) { walk(p.get('left')); walk(p.get('right')) }
      }
      walk(v.get('expression'))
      for (const id of ids) {
        const b = id.scope.getBinding(id.node.name)
        if (!b) continue
        let fn = b.path
        if (fn.isVariableDeclarator()) fn = fn.get('init')
        if (fn.isCallExpression() && fn.get('arguments.0')) fn = fn.get('arguments.0')   // useCallback(fn, deps)
        if (!fn.isFunction || !fn.isFunction()) continue
        fn.node.params.forEach((p, i) => {
          if (i === 0 || !isPattern(p)) return
          const key = id.node.name + ':' + i
          if (seen.has(key)) return
          seen.add(key)
          found.push({ name: id.node.name, prop: n, index: i, line: fn.node.loc.start.line })
        })
      }
    },
  })
  return found
}

function files(dir, out = []) {
  for (const f of readdirSync(dir)) {
    const p = join(dir, f)
    if (statSync(p).isDirectory()) { if (f !== 'node_modules') files(p, out) }
    else if (/\.(jsx|js)$/.test(f) && !/\.test\./.test(f)) out.push(p)
  }
  return out
}

let pass = 0, fail = 0
const check = (label, cond, extra = '') => { if (cond) { pass++; console.log('PASS', label) } else { fail++; console.log('FAIL', label, extra) } }

// the rule itself, driven
const BAD = `function Page(){ function send(text, { trusted = false } = {}) {} return <Panel onSend={open ? other : send} /> }\nfunction other(){}`
const GOOD = `function Page(){ function send(text, opts) { const trusted = !!(opts && opts.trusted) } return <Panel onSend={send} /> }`
const FIRST = `function Page(){ const pick = useCallback(({ id }) => {}, []); return <List onPick={pick} /> }`
const NOTCB = `function helper(a, { b = 1 } = {}) {} function Page(){ return <div onClick={() => helper(1)} /> }`
check('the exact shipped shape is caught (through a ?: choice too)', findNullUnsafeCallbacks(BAD).some((f) => f.name === 'send' && f.index === 1))
check('reading the value in the body is fine', findNullUnsafeCallbacks(GOOD).length === 0)
check('a destructured FIRST parameter is left alone (events, rows)', findNullUnsafeCallbacks(FIRST).length === 0)
check('a helper that is not handed over as a callback is left alone', findNullUnsafeCallbacks(NOTCB).length === 0)

const all = files(SRC)
const hits = []
for (const f of all) {
  let code; try { code = readFileSync(f, 'utf8') } catch { continue }
  for (const h of findNullUnsafeCallbacks(code)) hits.push(`${relative(SRC, f)}:${h.line} ${h.name} (handed over as ${h.prop}) destructures parameter ${h.index + 1}`)
}
check(`no callback in ${all.length} files destructures a parameter its caller may pass as null`, hits.length === 0, '\n  ' + hits.join('\n  '))

console.log(`\n${pass} passed, ${fail} failed`)
if (fail) throw new Error(`${fail} checks failed`)
