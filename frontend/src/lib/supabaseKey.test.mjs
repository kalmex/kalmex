// The source holds no key of any project: a build without settings gets an empty one.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

test('the app settings name no project key', () => {
  const source = readFileSync(new URL('../shell/config.js', import.meta.url), 'utf8')
  assert.match(source, /VITE_SUPABASE_ANON_KEY/, 'the file that reads the key')
  assert.doesNotMatch(source, /sb_(publishable|secret)_[A-Za-z0-9_-]{8,}|eyJ[A-Za-z0-9_-]{8,}/)
})
