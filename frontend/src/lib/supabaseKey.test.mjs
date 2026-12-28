// The source holds no key of any project: a build without settings gets an empty one.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

test('supabase.js names no project key', () => {
  const source = readFileSync(new URL('./supabase.js', import.meta.url), 'utf8')
  assert.doesNotMatch(source, /sb_(publishable|secret)_[A-Za-z0-9_-]{8,}|eyJ[A-Za-z0-9_-]{8,}/)
})
