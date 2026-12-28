// The generated walk of one outgoing item (src/hud/chat2/outgoing.walk*.test.mjs) at a chosen depth. Every check runs
// depth 5 (`npm run test:walk`, and the frontend step of tools/check.py, which runs each file with no switch); the
// nightly run is depth 7 (`npm run test:walk:nightly`). The switch is the environment variable KALMEX_WALK_DEPTH, set
// here so the same command works in every shell. Usage: node scripts/walk.mjs [depth]
import { spawnSync } from 'node:child_process'
import { readdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const depth = process.argv[2] || '5'
if (!/^[1-9]$/.test(depth)) {
  console.error(`walk depth must be 1 to 9, got ${depth}`)
  process.exit(2)
}
const frontend = fileURLToPath(new URL('..', import.meta.url))
const started = Date.now()
const directory = 'src/hud/chat2'
const files = readdirSync(new URL(`../${directory}/`, import.meta.url))
  .filter(name => name.startsWith('outgoing.walk') && name.endsWith('.test.mjs'))
  .sort().map(name => `${directory}/${name}`)
const run = spawnSync(process.execPath, ['--test', '--test-timeout=14400000', ...files],
  { cwd: frontend, stdio: 'inherit', env: { ...process.env, KALMEX_WALK_DEPTH: depth } })
console.log(`walk depth ${depth}: ${Math.round((Date.now() - started) / 1000)} s, exit ${run.status}`)
process.exit(run.status ?? 1)
