// The one list of Kalmex's own pages (backend/services/mind/places.json) names every page and window the app opens, under the
// name that stands on the screen, and no other. A page without its line here can not be opened by asking for it.
import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'

const src = (path) => readFileSync(new URL('../../' + path, import.meta.url), 'utf8')
const { places } = JSON.parse(readFileSync(new URL('../../../../backend/services/mind/places.json', import.meta.url), 'utf8'))
const all = (text, pattern) => [...text.matchAll(pattern)].map((m) => m[1])

// a window or a page that is no place to ask for: the chat one is in, the way back from a sign-in, a check that opened by itself
// (work:connections is the old address of Connections, one page since 27 Dec)
const NOT_ASKED_FOR = ['/chat', '/connections/return', 'system-check-auto', 'work:connections']

test('the list holds every page and window of the app, and nothing that is gone', () => {
  const windows = src('shell/workspace/WorkspaceWindows.jsx')
  const settings = src('shell/workspace/SettingsWindows.jsx').split('export function SettingsWindow')[1]
  const signed = all(src('shell/App.jsx'), /<Route path="([^"]+)" element=\{<RequireAuth>/g)
  const real = new Set([
    ...signed, ...all(windows, /area === '([a-z-]+)'/g),
    ...all(settings, /: cat === '([a-z-]+)'/g).map((part) => `settings:${part}`),
    ...all(settings, /group === '([a-z-]+)'/g).map((group) => `settings:business-profile:${group}`),
    ...all(src('shell/workspace/SecurityWindow.jsx'), /if \(place === '([a-z-]+)'\)/g).map((part) => `security:${part}`),
    ...all(windows, /part === '([a-z-]+)'/g).map((part) => `work:${part}`),
    ...all(src('hud/chat/ChatsWindow.jsx'), /place\?\.name === '([a-z:-]+)'/g),
    ...all(src('shell/workspace/UsageWindow.jsx'), /const all = part === '([a-z]+)'/g).map((part) => `usage:${part}`),
  ])
  for (const place of NOT_ASKED_FOR) assert.ok(real.delete(place) || windows.includes(place), place)
  const listed = places.map((p) => p.place.split('?')[0])
  assert.deepEqual([...new Set(listed)].sort(), [...real].sort())
})

test('a page is called what stands on the screen', () => {
  const words = JSON.parse(src('shell/i18n/locales/en.json'))
  const named = places.filter((p) => p.label)
  for (const { label, title } of named) assert.equal(title, words[label], label)
  assert.deepEqual(places.filter((p) => !p.label).map((p) => p.title), ['Home'], 'the screen gives home no name')
})

test('the button under an answer opens every place of the list, and no address that is no place', () => {
  const PLACE = new RegExp(/const PLACE = \/(.+)\/\n/.exec(src('hud/chat2/rows/OpenThis.jsx'))[1])
  for (const { place } of places) assert.match(place, PLACE)
  for (const other of ['/tasks?task=0b6f-1', 'result:0b6f-1', 'usage']) assert.match(other, PLACE)
  for (const bad of ['https://evil.example/', '//evil.example', 'javascript:alert(1)', '/\\evil.example', '', '/tasks/../x', 'mailto:a@b.example']) assert.doesNotMatch(bad, PLACE)
})

test('the windows an older answer names are places of the list', () => {
  const table = src('hud/chat2/rows/RequestRow.jsx').split('const GUIDE_WINDOWS')[1].split('}))')[0]
  const known = new Set(places.map((p) => p.place))
  for (const place of all(table, /: '([a-z/:-]+)'/g)) assert.ok(known.has(place), place)
})
