// Every file of the page that is loaded later comes through pageFile.js, and what it does when one does not come.
import test from 'node:test'
import assert from 'node:assert/strict'
import { globSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { pageFile } from './pageFile.js'

const src = fileURLToPath(new URL('../', import.meta.url))
// these do without the file when it does not come: the orb's particles ask for it themselves, the hand-over only loads ahead
const WITHOUT = ['hud/orb/OrbCore.jsx', 'hud/entrance/handover.js']
// only in a build for tests or on a developer's page
const DEVELOPER = ['shell/main.jsx', 'shell/dev/referenceGate.js']

test('no part of the page loads a file by itself', () => {
  const found = []
  for (const name of globSync('**/*.{js,jsx}', { cwd: src }).map(name => name.replaceAll('\\', '/'))) {
    const code = readFileSync(src + name, 'utf8').replace(/\/\*[\s\S]*?\*\/|^\s*\/\/.*$/gm, '')
    const alone = code.replace(/(?:pageFile|later)\(\(\) => import\(/g, '').match(/\bimport\(|\blazy\(/g)
    if (alone && name !== 'lib/pageFile.js') found.push(name)
  }
  assert.deepEqual(found.sort(), [...WITHOUT, ...DEVELOPER].sort())
})

test('it is asked for a few times, then the error goes on to whoever asked', async () => {
  let asked = 0
  const file = await pageFile(async () => { if (++asked < 3) throw new TypeError('no file'); return 'here' }, { pauses: [1, 1, 1] })
  assert.deepEqual([file, asked], ['here', 3])
  asked = 0
  await assert.rejects(pageFile(async () => { asked++; throw new TypeError('no file') }, { pauses: [1, 1, 1] }), /no file/)
  assert.equal(asked, 4)
})
