// Run the end-to-end tests with the browser builds kept inside this repository's ignored .cache folder
// (never installed system-wide). Chrome is the one installed on the computer.
//   node scripts/e2e.mjs                      every test, every browser
//   node scripts/e2e.mjs --project=chrome     one browser
//   node scripts/e2e.mjs --install            download the Firefox and WebKit builds first
import { spawnSync } from 'node:child_process'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const root = join(here, '..')
const env = { ...process.env, PLAYWRIGHT_BROWSERS_PATH: process.env.PLAYWRIGHT_BROWSERS_PATH || join(root, '..', '.cache', 'ms-playwright') }
const args = process.argv.slice(2)
const shell = process.platform === 'win32'

if (args.includes('--install')) {
  const r = spawnSync('npx', ['playwright', 'install', 'firefox', 'webkit'], { cwd: root, env, stdio: 'inherit', shell })
  if (r.status) process.exit(r.status)
  args.splice(args.indexOf('--install'), 1)
}
const r = spawnSync('npx', ['playwright', 'test', '--config', 'playwright.config.mjs', ...args], { cwd: root, env, stdio: 'inherit', shell })
process.exit(r.status ?? 1)
