// S18 - WORK-HANDOFF-S3 acceptance 4 on the chat screen (design checks/design-work-handoff Part 3 (b)): a question the
// model wrote shows its fields (at most 4, with their choices) and "Use your defaults" while the round is open; the
// button sends the person's own message once; a side answer keeps the question open;
// a code-built form (a stop's confirm) never shows it. The real screen over a fake stream (deliveryFakes.mjs).
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { act } from 'react-test-renderer'
import { byTestId, chatScreen } from './deliveryFakes.mjs'
import { ev, received, routing } from './eventFakes.mjs'
import { questionOf } from './requestState.js'

const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen(options = {}) {
  const s = await chatScreen(options)
  OPEN.push(s)
  return s
}
const FIELDS = [{ key: 'date', label: 'Which day?', kind: 'date', required: true },
  { key: 'guests', label: 'How many guests?', kind: 'text', required: true },
  { key: 'budget', label: 'What budget?', kind: 'choice', options: ['Small', 'Medium', 'Large'], required: false }]
const asked = (seq, rid, form) => [
  received(seq, rid, 'Plan our studio open day'),
  ev(seq + 1, 'request.outcome', rid, { outcome: 'ask', basis: 'chat', routing: routing() }),
  ev(seq + 2, 'answer.committed', rid, { kind: 'ask', text: 'A few details change the plan.', text_chars: 30,
    form: { form_id: rid, title: 'The open day', for_tool: null, work_item_id: null, fields: FIELDS, ...form },
    notes: [], links: [], outputs: [], option: '', cost_usd: null }),
  ev(seq + 3, 'request.state', rid, { state: 'answered' })]
const text = (s) => byTestId(s.ui, 'chat2-ask-field').map(n => n.children.join(''))

test('a model question shows its fields and Use your defaults; the button sends the message once', async () => {
  const s = await screen()
  await s.push(asked(1, 'q1'))
  assert.deepEqual(text(s), ['Which day?', 'How many guests?', 'What budget?'])
  assert.equal(s.count('chat2-form-elsewhere'), 1)
  assert.equal(s.count('chat2-just-pick'), 1)
  await s.click('chat2-just-pick')
  const sent = s.posts('person')
  assert.equal(sent.length, 1)
  assert.equal(sent[0].body.message, 'Use your defaults')
  assert.deepEqual(sent[0].body.ask_reply, { question: 'q1', rows: [], pick: true })
})

test('a question stands as it was asked, with or without a question mark', async () => {
  const s = await screen()
  const labels = ['Test card - choose an option:', 'The name on the invoice', 'Which day?']
  await s.push(asked(1, 'q1', { fields: labels.map((label, n) => ({ key: `q${n}`, label, kind: 'choice', free: true, options: ['One', 'Two'] })) }))
  assert.deepEqual(text(s), labels)
})

test('every field is answered in place: a tap picks a choice, a box takes words, Send sends one message', async () => {
  const s = await screen()
  await s.push(asked(1, 'q1'))
  // the two fields without choices get a text box (a date opens the picker), the field with choices its buttons
  const boxes = byTestId(s.ui, 'chat2-ask-input')
  assert.deepEqual(boxes.map(b => b.props.type), ['date', 'text'])
  assert.equal(s.count('chat2-ask-option'), 3)
  assert.equal(byTestId(s.ui, 'chat2-ask-send')[0].props.disabled, true)
  await act(async () => boxes[1].props.onChange({ target: { value: ' 40 ' } }))
  await s.click('chat2-ask-option', 1)
  const pressed = byTestId(s.ui, 'chat2-ask-option').map(b => b.props['aria-pressed'])
  assert.deepEqual(pressed, [false, true, false])
  assert.equal(byTestId(s.ui, 'chat2-ask-send')[0].props.disabled, false)
  await s.click('chat2-ask-send')
  const sent = s.posts('person')
  assert.equal(sent.length, 1)
  // the empty date is left for Kalmex to pick; one line a field, the person's own message
  assert.equal(sent[0].body.message, 'How many guests?: 40\nWhat budget?: Medium')
  assert.deepEqual(sent[0].body.ask_reply, { question: 'q1', rows: ['guests', 'budget'], pick: false })
  // one press, one message: the controls are gone at once, the fields stay as they were asked
  assert.equal(s.count('chat2-ask-option') + s.count('chat2-ask-input') + s.count('chat2-ask-send') + s.count('chat2-just-pick'), 0)
  assert.equal(s.count('chat2-ask-field'), 3)
})

test('a second tap clears a choice; after the round the fields are shown without controls', async () => {
  const s = await screen()
  await s.push(asked(1, 'q1'))
  await s.click('chat2-ask-option', 2)
  await s.click('chat2-ask-option', 2)
  assert.equal(byTestId(s.ui, 'chat2-ask-send')[0].props.disabled, true)
  await s.push([received(5, 'q2', 'Saturday, 40 guests')])
  assert.equal(s.count('chat2-ask-option') + s.count('chat2-ask-input') + s.count('chat2-ask-send'), 0)
  assert.deepEqual(text(s), ['Which day?', 'How many guests?', 'What budget?'])
})

test('one round: after a later request of the person the button is gone', async () => {
  const s = await screen()
  await s.push([...asked(1, 'q1'), received(5, 'q2', 'Saturday, 40 guests')])
  assert.equal(s.count('chat2-just-pick'), 0)
  assert.deepEqual(text(s), ['Which day?', 'How many guests?', 'What budget?'])
})

test('a code-built form and another person\'s question never show Use your defaults', () => {
  const state = (form, author = 'p1') => ({ requests: { q1: { id: 'q1', seq: 1, authorId: author,
    answer: { kind: 'ask', writtenBy: 'conversation', form: { form_id: 'q1', fields: FIELDS, ...form } } } } })
  assert.equal(questionOf(state({ purpose: 'confirm' }), 'q1', { me: 'p1' }), null)
  assert.equal(questionOf(state({}, 'p2'), 'q1', { me: 'p1' }).canPick, false)
  const many = questionOf(state({ fields: [...FIELDS, ...FIELDS] }), 'q1', { me: 'p1' })
  assert.equal(many.fields.length, 2 * FIELDS.length)
  assert.equal(questionOf(state({}), 'q1', { me: 'p1' }).canPick, true)
})

test('a side answer restores the last choice and defaults keep a selected row', async () => {
  const s = await screen()
  await s.push(asked(1, 'q1'))
  await s.click('chat2-ask-option', 0)
  await s.push([received(5, 'q2', 'Is Saturday busy?'),
    ev(6, 'request.outcome', 'q2', { outcome: 'answer', basis: 'chat', routing: routing() }),
    ev(7, 'answer.committed', 'q2', { kind: 'answer', text: 'Usually.', text_chars: 8,
      notes: [{ open_ask: 'q1' }], links: [], outputs: [], option: '', cost_usd: null })])
  assert.equal(byTestId(s.ui, 'chat2-ask-option')[0].props['aria-pressed'], true)
  await s.click('chat2-just-pick')
  assert.equal(s.posts('person')[0].body.message, 'What budget?: Small\nUse your defaults')
})

test('a question the answer itself ends with is not printed again above its buttons; one it does not ask is', async () => {
  for (const [words, hidden] of [['Which page would you like to open?', true], ['**Which page?**', true], ['I found two pages.', undefined]]) {
    const s = await screen()
    await s.push(asked(1, 'q1', { title: '', fields: [{ key: 'q1', label: 'Which page do you mean?', kind: 'choice', free: true, options: ['Usage', 'Region and money'] }] })
      .map(e => (e.type === 'answer.committed' ? { ...e, data: { ...e.data, text: words, text_chars: words.length } } : e)))
    assert.deepEqual(text(s), ['Which page do you mean?'])                    // the buttons keep their name for a screen reader
    assert.equal(byTestId(s.ui, 'chat2-ask-field')[0].props.hidden, hidden, words)
    assert.equal(s.count('chat2-ask-option'), 2)
  }
})
