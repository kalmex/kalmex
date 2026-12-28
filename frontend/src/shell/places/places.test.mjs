// The path of opened places, as plain data: where Back leads, what X closes, and that going around never makes it longer.
import test from 'node:test'
import assert from 'node:assert/strict'
import { closing, hasBack, opening, pathOf } from './places.js'

const path = (...names) => names.map((name) => ({ id: name, name }))
const after = (before, name) => {
  const { keep, add } = opening(before, { id: 'new', name })
  return [...before.slice(0, keep), ...add]
}
const names = (list) => list.map((p) => p.name)

test('Back leads to the place before, whichever door was used; a place stands on the path once', () => {
  const customers = after(after(path('businesses'), 'settings:business-profile'), 'settings:business-profile:customers')
  assert.deepEqual(names(customers), ['businesses', 'settings:business-profile', 'settings:business-profile:customers'])
  assert.deepEqual(names(after(path('models'), 'models')), ['models'], 'the same place twice in a row counts once')
  let round = path('businesses', 'system-check')
  for (let i = 0; i < 5; i += 1) round = after(after(round, 'connections'), 'system-check')
  assert.deepEqual(names(round), ['businesses', 'connections', 'system-check'])
  assert.equal(round.at(-1).id, 'system-check', 'the place opened again is the one that was left')
})

test('X closes everything down to the screen it stands on: the deck stays, the home and the chat are under the path', () => {
  assert.equal(closing(path('businesses', 'settings', 'settings:region')), 3)
  assert.equal(closing(path('businesses', '/tasks')), 2)
  assert.equal(closing(path('/deck', 'businesses', 'settings')), 2)
  assert.equal(closing(path('businesses', '/deck')), 2, 'the deck closes to where the way to it began')
  // a list opened on the deck is a part of it: it closes with the deck, and a window over it closes down to the list
  assert.equal(closing(path('/deck', 'deck:mails')), 2)
  assert.equal(closing(path('/deck', 'deck:mails', 'connections')), 1)
  assert.equal(closing(path('deck:mails')), 1)
})

test('Back stands only where it leads elsewhere than X', () => {
  for (const one of [path('/tasks'), path('facts'), path('/deck', 'businesses')]) assert.equal(hasBack(one), false, names(one).join())
  for (const two of [path('businesses', '/tasks'), path('/deck', 'businesses', 'settings'), path('businesses', '/deck')]) {
    assert.equal(hasBack(two), true, names(two).join())
  }
  assert.equal(hasBack([]), false)
})

test('a path belongs to one person in one business; an address opened by itself has none', () => {
  const state = { places: { scope: 'p1:w1', base: 'home', path: path('facts') } }
  assert.deepEqual(names(pathOf(state, 'p1:w1', 'k').path), ['facts'])
  assert.deepEqual(pathOf(state, 'p1:w2', 'k'), { base: 'k', path: [] })
  assert.deepEqual(pathOf(null, 'p1:w1', 'k'), { base: 'k', path: [] })
})
