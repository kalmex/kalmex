// S10.33 point 4: the first lines of a document card hold no markdown signs, in every block, for the text of every provider.
import test from 'node:test'
import assert from 'node:assert/strict'
import { firstLines, shownLater } from './documents.js'

const TABLE = '# Find the current copper price\n\n| Benchmark | Price | Source |\n|---|---|---|\n| LME Copper | **$11,696.00** | [Westmetall](https://www.westmetall.com/en/markdown.php) |\n'

test('a table cell with bold and a link is plain text', () => {
  const got = firstLines(TABLE, 'Find the current copper price')
  assert.ok(!/\*\*|\]\(|\[/.test(got), got)
  assert.match(got, /\$11,696\.00/)
  assert.match(got, /westmetall\.com|Westmetall/i)
})

test('every block kind gives plain lines', () => {
  const text = '# T\n\nA **bold** and [site](https://example.com/a) and `code`.\n\n- one **x**\n- [two](https://example.com/b)\n\n> quoted **q**\n\n```\ncode **kept?**\n```\n'
  const got = firstLines(text, 'T')
  assert.ok(!/\*\*|\]\(|`/.test(got), got)
})

test('a report stands once in the chat: with its end, not under its question too', () => {
  const state = { order: ['asked', 'other', 'end'], outputs: { a: { result_id: 'r1', requestId: 'asked' }, b: { result_id: 'r1', requestId: 'end' }, c: { result_id: 'r2', requestId: 'asked' } } }
  assert.equal(shownLater(state.outputs.a, 'asked', state), true)
  assert.equal(shownLater(state.outputs.b, 'end', state), false)
  assert.equal(shownLater(state.outputs.c, 'asked', state), false)
  assert.equal(shownLater({ result_id: null }, 'asked', state), false)
})
