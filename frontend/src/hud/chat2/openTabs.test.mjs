// Which message the screen opens by itself: the rows the server is held to as well (backend/tests/test_mind_openable.py).
import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { aloneOf, openOnce, openedBy, openedFor, sentHere, siteOf } from './openTabs.js'
import { requestBody } from './requestStream.js'
import { messageKind } from './frameContract.mjs'
import { act } from 'react-test-renderer'
import { byTestId, chatScreen } from './deliveryFakes.mjs'

const read = path => JSON.parse(readFileSync(new URL('../../../../backend/' + path, import.meta.url), 'utf8'))
const { alone, rows, pages } = read('tests/data/open_alone.json')
// the list as GET /brain/v2/sites gives it (services/mind/places.py for_screen)
const around = /^AROUND = r'(.*)'$/m.exec(readFileSync(new URL('../../../../backend/services/mind/places.py', import.meta.url), 'utf8'))[1]
const bare = name => new RegExp(around).exec(name)[1]
const own = read('services/mind/places.json').places.map(page => {
  const names = [page.title.toLowerCase(), ...page.words].map(bare)
  return { place: page.place, names, near: names.filter(name => name.length >= 6 && !(page.strict || []).includes(name)) }
})
const list = { alone, around, pages: own, sites: read('services/mind/sites.json').sites }

test('the screen and the server decide alike which message is only "open" and a site', () => {
  assert.ok(rows.length > 50)
  for (const [message, name] of rows) assert.equal(siteOf(message, list)?.names[0] ?? null, name, JSON.stringify(message))
})

test('the screen and the server decide alike which message is only "open" and a page of Kalmex', () => {
  assert.ok(pages.length > 50)
  for (const [message, place] of pages) assert.equal(aloneOf(message, list)?.place ?? null, place, JSON.stringify(message))
  for (const [message, name] of rows) assert.equal(aloneOf(message, list)?.address ?? null, list.sites.find(s => s.names[0] === name)?.address ?? null, message)
})

test('without the list, or with an address that is no safe web address, the press opens nothing', () => {
  for (const none of [null, undefined, {}]) {
    assert.equal(siteOf('open youtube', none), null)
    assert.equal(aloneOf('open settings', none), null)
  }
  assert.deepEqual(aloneOf('open youtube', { alone, sites: list.sites }), { address: 'https://www.youtube.com/' }, 'a server without the list of pages')
  for (const address of ['javascript:alert(1)', 'http://www.youtube.com/', '']) {
    assert.equal(siteOf('open youtube', { alone, sites: [{ names: ['youtube'], address }] }), null, address)
  }
})

test('what a message opens, opens once, and only in the page that sent it', () => {
  let n = 0
  openOnce('elsewhere', () => { n += 1 })
  assert.deepEqual([n, openedBy('elsewhere')], [0, undefined])
  sentHere('a')
  for (let i = 0; i < 2; i += 1) openOnce('a', () => { n += 1; return false })
  assert.deepEqual([n, openedBy('a')], [1, false])
  openedFor('b', true)
  openOnce('b', () => { n += 1 })
  assert.deepEqual([n, openedBy('b')], [1, true])
})

test('what the press opened goes with its message, in the contract, on every post of it', () => {
  const opened = { address: 'https://www.youtube.com/', tab: false }
  const body = requestBody({ id: 'r1', message: 'open youtube', values: { opened } })
  assert.deepEqual(body, { id: 'r1', message: 'open youtube', opened })
  assert.equal(messageKind('POST', '/brain/v2/chats/c1/requests', body), 'send.person')
  assert.equal(messageKind('GET', '/brain/v2/sites', null), 'sites')
  assert.equal(messageKind('POST', '/brain/v2/chats/c1/requests', { ...body, opened: { ...opened, more: 1 } }), null)
})

test('a page of Kalmex opens with the message that asks for it, and the message still goes out once', async () => {
  const s = await chatScreen({ onPost: () => 202 })
  const json = s.backend.json
  s.backend.json = async path => (path === '/brain/v2/sites' ? list : json(path))
  await s.settings('connections')
  await s.settings(null)                       // the list is read again when that window closes
  const type = async words => {
    await act(async () => byTestId(s.ui, 'chat2-input')[0].props.onChange({ target: { value: words } }))
    await s.click('chat2-send')
  }
  await type('open setings')
  await type('open the settings and tell me what is there')
  assert.deepEqual(s.posts().map(p => [p.body.message, p.body.opened ?? null]), [['open setings', { address: 'settings', tab: true }],
    ['open the settings and tell me what is there', null]], 'the second one is for the AI')
  assert.equal(byTestId(s.ui, 'chat2-input')[0].props.value, '')
  await s.unmount()
})
