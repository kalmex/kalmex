// The postal address in the web app: each country's order and words, trimming, and the gentle checks.
import test from 'node:test'
import assert from 'node:assert/strict'
import { addressProblems, addressRows, cleanAddress, postalWord, regionWord } from './addresses.js'

test('each country writes its address its own way, the country last', () => {
  assert.deepEqual(addressRows('US'), ['street', 'unit', 'city', 'postal_code', 'region', 'country'])
  assert.deepEqual(addressRows('IL'), ['street', 'unit', 'postal_code', 'city', 'country'])
  assert.deepEqual(addressRows('GB'), ['street', 'unit', 'city', 'postal_code', 'country'])
  assert.deepEqual(addressRows('KE'), addressRows('GB'), 'a country not in the table gets the default')
  assert.deepEqual(addressRows(''), addressRows('GB'))
  assert.equal(postalWord('US'), 'zip')
  assert.equal(postalWord('CA'), 'postal')
  for (const c of ['US', 'BR', 'IN', 'MX', 'AU']) assert.equal(regionWord(c), 'state')
  assert.equal(regionWord('CA'), 'province')
  assert.equal(regionWord('DE'), null)
})

test('values are trimmed, empty ones dropped, a region only where the country uses one', () => {
  assert.deepEqual(cleanAddress({ street: '  1  Main St ', unit: ' ', city: 'Austin', region: 'TX', postal_code: ' 78701 ', country: 'us', extra: 'x' }),
    { street: '1 Main St', city: 'Austin', region: 'TX', postal_code: '78701', country: 'US' })
  assert.deepEqual(cleanAddress({ city: 'Berlin', region: 'Berlin', country: 'DE' }), { city: 'Berlin', country: 'DE' })
})

test('city and country are needed only once anything is filled in', () => {
  assert.deepEqual(addressProblems({}), [])
  assert.deepEqual(addressProblems({ street: ' ', country: '' }), [])
  assert.deepEqual(addressProblems({ street: '1 Main St' }), ['city', 'country'])
  assert.deepEqual(addressProblems({ street: '1 Main St', country: 'US' }), ['city'])
  assert.deepEqual(addressProblems({ city: 'Austin', country: 'US', postal_code: 'not a zip' }), [])
})
