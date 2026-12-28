import test from 'node:test'
import assert from 'node:assert/strict'
import { replyBlocks, withoutTypedFigures } from './answerBlocks.js'

test('a reply is split into answer, table and list cards', () => {
  const blocks = replyBlocks('Here are the numbers.\n\n| Month | Sales |\n|---|---|\n| May | 10 |\n| June | 12 |\n\nTop items:\n- one\n- two\n- three\n\nThat is all.')
  assert.deepEqual(blocks.map(b => b.type), ['answer', 'table', 'answer', 'list', 'answer'])
  assert.deepEqual(blocks[1], { type: 'table', head: ['Month', 'Sales'], rows: [['May', '10'], ['June', '12']] })
  assert.deepEqual(blocks[3].items, ['one', 'two', 'three'])
  assert.deepEqual(replyBlocks('- only\n- two').map(b => b.type), ['answer'])               // two items stay text
})

test('adjacent plain and numbered lists keep their own markers and starting number', () => {
  const blocks = replyBlocks('4. First\n5. Second\n6. Third\n- Red\n- Blue\n- Green')
  assert.deepEqual(blocks.map(b => [b.ordered, b.start, b.items]), [
    [true, 4, ['First', 'Second', 'Third']], [false, undefined, ['Red', 'Blue', 'Green']],
  ])
})

test('an amount typed inside figure braces never shows its braces (remark 93)', () => {
  for (const typed of ['{{8377.15}}', '{{123}}', '{{ 1,200 }}', '{{-12}}', '{{\u20aa40}}', '{{$5.10}}']) {
    const out = withoutTypedFigures(`The total is ${typed} ILS.`, '[missing]')
    assert.equal(out, 'The total is [missing] ILS.', typed)
  }
  for (const text of ['Write {{ name }} here.', 'Set ${{ secrets.X }}.', 'Use {{title}}.']) assert.equal(withoutTypedFigures(text, 'x'), text)
})
