// Where a customer's name belongs in a text (27 Dec 2026).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { clientDoc, edited, filled, hasSpot, isAddress, isLetter, known, picked, placesOf, suggested } from './clientText.js'

const dana = { id: '1', name: 'Dana $1 Cohen', email: 'dana@example.com' }

test('the words that stand for a customer are found however a model writes them, and nothing else in brackets', () => {
  for (const spot of ['[Client Name]', '[client name]', '[Client name]', "[Client's Name]", '[Customer]', '[the client]', '[Name]', '[Recipient Name]', '[Name of the client]', '[Customer First Name]', '[\u05e9\u05dd \u05d4\u05dc\u05e7\u05d5\u05d7]']) {
    assert.equal(filled(`Hi ${spot},`, dana), 'Hi Dana $1 Cohen,', spot)
    assert.ok(hasSpot(`Hi ${spot},`), spot)
  }
  for (const other of ['[Your Name]', '[Date]', '[Company name]', '[client list](https://example.com)', '[x] done', 'client name', '[Phone number]']) {
    assert.equal(filled(other, dana), other)
    assert.ok(!hasSpot(other), other)
  }
  assert.equal(filled('Hi [Client Name],', null), 'Hi [Client Name],')
})

test('a letter is titled by its own subject, and its file is named after the customer', () => {
  const text = 'Here is an offer:\n\n**Subject:** Special offer: 50% off\n\nHi [Client Name],'
  assert.deepEqual(clientDoc({ title: 'wrtie an offer', text }, dana), { title: 'Special offer: 50% off', text: text.replace('[Client Name]', dana.name), name: 'Special offer: 50% off - Dana $1 Cohen' })
  assert.equal(clientDoc({ title: 'My report', text }, null, false).title, 'My report')
  assert.equal(clientDoc({ title: 'Offer for [Client Name]', text: 'x' }, dana).name, 'Offer for Dana $1 Cohen')
  assert.equal(clientDoc({ title: 'What is new?', text: 'Nothing.' }, null).name, 'What is new?')
})

test('everybody known stands once, customers first; an address is looked for among those who have one', () => {
  const customers = [{ id: 1, name: 'Dana Cohen', company: 'Cohen Ltd', email: 'Dana@example.org' }, { id: 2, name: 'Noa Levi', email: '' }]
  const people = [{ name: 'Dana', email: 'dana@example.org' }, { name: 'Tal', email: 'tal@example.org' }, { name: '', email: 'info@shop.example' }]
  const names = (said, kind) => known(customers, people, said, kind).map(p => [p.name || p.email, p.note])
  assert.deepEqual(names('', 'name'), [['Dana Cohen', 'Cohen Ltd'], ['Noa Levi', ''], ['Tal', 'tal@example.org']])
  assert.deepEqual(names('', 'email'), [['Dana Cohen', 'Dana@example.org'], ['Tal', 'tal@example.org'], ['info@shop.example', '']])
  assert.deepEqual(names('cohen da', 'email'), [['Dana Cohen', 'Dana@example.org']])
  assert.deepEqual(known(null, null, 'x', 'name'), [])
  for (const good of ['a@example.com', 'dana.levi+x@mail.example.org']) assert.ok(isAddress(good), good)
  for (const bad of ['dana', 'dana@', 'dana@x', 'a@example.com, c@example.com', 'a b@example.com']) assert.ok(!isAddress(bad), bad)
})

test('somebody from the list brings both; what was typed stays until it is typed again', () => {
  const tal = { name: 'Tal', email: 'tal@example.org' }, noa = { name: 'Noa', email: '' }
  let c = picked(null, tal, 'email')
  assert.deepEqual([c.name, c.email], ['Tal', 'tal@example.org'])
  c = picked(c, noa, 'name')
  assert.deepEqual([c.name, c.email], ['Noa', ''], 'the address of another person does not stay')
  c = picked(c, { email: 'new@example.org' }, 'email', true)
  assert.deepEqual([c.name, c.email], ['Noa', 'new@example.org'])
  c = picked(c, tal, 'name')
  assert.deepEqual([c.name, c.email], ['Tal', 'new@example.org'])
  c = picked(picked(null, { name: 'Mr Stone' }, 'name', true), tal, 'email')
  assert.deepEqual([c.name, c.email], ['Mr Stone', 'tal@example.org'])
})

const cases = JSON.parse(readFileSync(new URL('./openPlaces.cases.json', import.meta.url), 'utf8'))
test('the open places of a letter are the ones the server finds, the name of the customer apart', () => {
  for (const { subject, text, places } of cases) assert.deepEqual(placesOf(subject, text).filter(p => p.nth === 1).map(p => p.place), places, text)
  assert.deepEqual(placesOf('', 'Hi [Client name], from [date] to [date].\nOn [date] we open.').map(p => p.key), ['date', 'date\n2'], 'twice in one line are two, in another line it is the first')
  assert.ok(isLetter('Subject: Hello\n\nHi') && isLetter('Hi [Client name]') && !isLetter('Write [amount] where the sum goes.'))
})

test('what is put into a place stands there once, with the signs and words around it', () => {
  const put = (text, places, more) => filled(text, { places, ...more })
  assert.equal(put('Pay $[amount] by [due date].', { amount: '$400', 'due date': '4 January 2027' }), 'Pay $400 by 4 January 2027.')
  assert.equal(put('Pay $[amount]', { amount: '400' }), 'Pay $400')
  assert.equal(put('[discount]% off for [number of days] days', { discount: '20%', 'number of days': '14 days' }), '20% off for 14 days')
  assert.equal(put('Our [service], the [colour].\n[phone]', { service: '', colour: '', phone: '' }), 'Our, the.\n')
  assert.equal(put('from [date] to [date]', { date: '1 May' }), 'from 1 May to [date]')
  assert.equal(put('from [date] to [date]', { date: '1 May' }, { loose: true }), 'from 1 May to 1 May')
  assert.equal(put('[amount]', { amount: '$1 $& [amount]' }), '$1 $& [amount]', 'typed as it is')
  assert.equal(filled('Hi [Client name], [amount]', { name: 'Dana', places: { amount: '5' } }), 'Hi Dana, 5')
})

test('a text that is changed by hand keeps its places, and what was written over is the words of the person', () => {
  const text = 'Hi [Client name],\nInvoice [invoice number] of $[amount] is late. From [date] to [date].'
  const client = { name: 'Dana', places: { 'invoice number': '1042', amount: '$400' } }, now = filled(text, client)
  const type = next => edited(text, client, next)
  assert.equal(type(now), text)
  assert.equal(type(now.replace('is late', 'was due')), text.replace('is late', 'was due'))
  assert.equal(type(now + ' Bye'), text + ' Bye')
  assert.equal(type('Now: ' + now), 'Now: ' + text)
  assert.equal(type(now.replace('1042', '1043')), text.replace('[invoice number]', '1043'))
  assert.equal(type(now.replace('From [date]', 'From May')), text.replace('From [date]', 'From May'))
  assert.equal(type(''), '')
  for (const next of [now.replace('$400', '€400'), now.slice(3), now.slice(0, 20), now.replace('Dana', ''), now + now]) assert.equal(filled(type(next), client), next, 'the screen shows what was typed')
  assert.deepEqual(picked({ name: 'Dana', email: '', places: { amount: '5' } }, { name: 'Tal', email: 'tal@example.org' }, 'name').places, { amount: '5' }, 'another customer, the same letter')
})

test('a draft for nobody begins with whom its words name, else with the first known, never with its own box', () => {
  const customers = [{ id: 1, name: 'Dana Cohen', email: 'dana@example.org' }], people = [{ name: 'Tal Stone', email: 'me@example.org' }, { name: 'Noa Levi', email: 'noa@example.org' }]
  const who = more => suggested(customers, people, more)?.email
  assert.equal(who({ words: 'write to Noa that we open' }), 'noa@example.org')
  assert.equal(who({ words: 'a new offer' }), 'dana@example.org')
  assert.equal(suggested([], people, { own: ['', 'Me@example.org'] }).email, 'noa@example.org')
  assert.equal(suggested([], [], {}), undefined)
  assert.equal(suggested(customers, people, { to: 'Noa@example.org' }).name, 'Noa Levi')
  assert.equal(suggested(customers, people, { to: 'new@example.org' }), undefined)
  // an address the AI made up gives way to somebody the words name, and to nobody else
  assert.equal(who({ to: 'noa@example.com', unsure: true, words: 'remind Noa of the invoice' }), 'noa@example.org')
  assert.equal(who({ to: 'x@example.com', unsure: true, words: 'remind them of the invoice' }), undefined)
  const one = picked(null, customers[0], 'email')
  assert.deepEqual([picked(one, { email: 'x@example.org' }, 'email', true).name, picked(picked(null, { name: 'Dana', email: '' }, 'name'), { email: 'x@example.org' }, 'email', true).name], ['', 'Dana'],
    'the name that came with an address goes with it; one that was chosen stays')
})
