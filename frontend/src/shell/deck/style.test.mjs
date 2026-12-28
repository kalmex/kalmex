// The deck marks its parts with short words (data-day, data-list). Its styles must never reach a part of another screen that carries
// the same word: on 26 Dec 2026 they pulled the task window's row of days apart, and each of the two was right by itself.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

test('every style of the deck stands inside the deck', () => {
  const css = readFileSync(new URL('./deck.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
  const selectors = [...css.matchAll(/([^{}]+)\{/g)].map((m) => m[1].trim()).filter((s) => s && !s.startsWith('@') && !/^(from|to|[\d.]+%)/.test(s))
  assert.ok(selectors.length > 100)
  const split = (s) => { let depth = 0, one = ''; const all = []; for (const c of s) { if ('(['.includes(c)) depth++; if (')]'.includes(c)) depth--; if (c === ',' && !depth) { all.push(one); one = '' } else one += c } return [...all, one].map((x) => x.trim()) }
  assert.deepEqual(selectors.flatMap(split).filter((s) => !/^(\[data-deck-page\]|\[data-k-id="deck"\]|:where\(\[data-deck-page\]\) )/.test(s)), [])
})
