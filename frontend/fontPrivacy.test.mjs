import assert from 'node:assert/strict'
import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontend = fileURLToPath(new URL('.', import.meta.url))
const kit = fileURLToPath(new URL('../packages/kalmex-ui/src/', import.meta.url))
const remoteFont = /fonts\.(googleapis|gstatic)\.com/i
const hits = []

function check(file) {
  if (remoteFont.test(readFileSync(file, 'latin1'))) hits.push(file)
}

function walk(directory, include) {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name)
    if (entry.isDirectory()) walk(path, include)
    else if (entry.isFile() && include(entry.name)) check(path)
  }
}

if (process.argv.includes('--dist')) {
  const dist = join(frontend, 'dist')
  assert.ok(existsSync(join(dist, 'index.html')), 'Build the production frontend before scanning dist')
  walk(dist, () => true)
} else {
  const isSource = (name) => !/\.test\.[cm]?[jt]sx?$/.test(name)
  walk(join(frontend, 'src'), isSource)
  walk(join(frontend, 'public'), isSource)
  walk(kit, isSource)
  for (const entry of readdirSync(frontend, { withFileTypes: true })) {
    if (entry.isFile() && isSource(entry.name)) check(join(frontend, entry.name))
  }
}

assert.deepEqual(hits, [], 'Google Fonts hosts must be absent from app source and build output')
console.log(`Google Fonts guard passed (${process.argv.includes('--dist') ? 'build' : 'source'})`)
