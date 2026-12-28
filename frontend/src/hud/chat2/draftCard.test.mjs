// S18 - LINES-RULES-G1 on the chat screen: an answer whose record holds a draft note draws the draft as a card ("Draft
// for <for>. Nothing was sent." with Copy), the words around it as Kalmex's words, and the line under it that
// names what the person did not give. The card is cut where code put it (UTF-16 units), never found by reading the words. The real screen over a
// fake stream (deliveryFakes.mjs).
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { byTestId, chatScreen, shown } from './deliveryFakes.mjs'
import { ev, received, routing } from './eventFakes.mjs'

const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })
async function screen() {
  const s = await chatScreen({})
  OPEN.push(s)
  return s
}
const SAY = 'Here is a draft for her. 🙂'
const BODY = 'Dear Mrs. Levi, I am sorry the air conditioning still blows warm air. 🙏 When can you bring the car in?'
const LINE = 'Check before you send: a free check is not from you.'
// the draft's text as the card's data part holds it
const draftText = (s) => [].concat(byTestId(s.ui, 'chat2-draft-text')[0].props.children).filter(x => typeof x === 'string').join('')
const committed = (seq, rid, text, notes) => [
  ev(seq, 'request.outcome', rid, { outcome: 'answer', routing: routing() }),
  ev(seq + 1, 'answer.committed', rid, { kind: 'answer', text, text_chars: text.length, notes, links: [], outputs: [],
    option: '', cost_usd: null, reply_to_seq: 1 }),
  ev(seq + 2, 'request.state', rid, { state: 'answered' })]

test('a draft note draws one draft card with its title, its text and Copy; the say line stays words', async () => {
  const text = `${SAY}\n\n${BODY}`
  const start = SAY.length + 2                         // UTF-16 units: JavaScript's own string length
  const s = await screen()
  await s.push([received(1, 'q1', 'Draft Mrs. Levi a message'), ...committed(2, 'q1', text,
    [{ draft: { for: 'Mrs. Levi', start, end: text.length } }])])
  assert.equal(s.count('chat2-draft'), 1)
  assert.equal(draftText(s), BODY)
  assert.ok(shown(s.ui).includes('Draft for Mrs. Levi. Nothing was sent.'))
  assert.equal(s.count('chat2-draft-copy'), 1)
  assert.ok(shown(s.ui).includes(SAY))
})

test('the line about a draft stands under the card, outside it', async () => {
  const kept = 'Dear Mrs. Levi, I am sorry about the air conditioning. You get a free check.'
  const text = `${SAY}\n\n${kept}\n\n${LINE}`
  const start = SAY.length + 2
  const s = await screen()
  await s.push([received(1, 'q1', 'Draft Mrs. Levi a message'), ...committed(2, 'q1', text,
    [{ draft: { for: 'Mrs. Levi', start, end: start + kept.length } }])])
  assert.equal(draftText(s), kept)
  assert.ok(shown(s.ui).includes(LINE))
  assert.ok(!String(draftText(s)).includes('Check before you send'))
})

test('an answer with no draft note, or a note that does not fit its words, draws no card', async () => {
  const s = await screen()
  await s.push([received(1, 'q1', 'Hello'), ...committed(2, 'q1', 'Hello there.', [])])
  await s.push([received(5, 'q2', 'Again'), ...committed(6, 'q2', 'Short words.',
    [{ draft: { for: 'X', start: 3, end: 999 } }])])
  assert.equal(s.count('chat2-draft'), 0)
  assert.ok(shown(s.ui).includes('Short words.'))
})

test('an answer stored with offer choices opens as its words and its draft, with no choice left to press', async () => {
  const text = `${SAY}\n\n${BODY}\n\n${LINE}`
  const start = SAY.length + 2
  const s = await screen()
  await s.push([received(1, 'q1', 'Draft Mrs. Levi a message'), ...committed(2, 'q1', text,
    [{ draft: { for: 'Mrs. Levi', start, end: start + BODY.length, repaired: true, left_out: ['free_work'],
      offers: [{ what: 'a free check', message: 'Offer a free check in this draft.' }], offer_line: LINE } }])])
  assert.equal(draftText(s), BODY)
  assert.ok(shown(s.ui).includes(LINE))
  assert.ok(!shown(s.ui).includes('Offer a free check'))
})
