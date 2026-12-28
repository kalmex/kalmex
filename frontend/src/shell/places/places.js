// The one path of opened places, as plain data (the browser's part is Places.jsx). A place is a window over a screen
// ('settings:region', 'facts') or a page with its own address ('/tasks', '/history?thread=...'). The path holds every
// place opened since the screen it began on, in order, each once.

export const isPage = (name) => name.startsWith('/')
/** A page that windows open over, like the home and the chat: X on a window over it closes down to it. */
const isScreen = (name) => /^\/deck(?=$|\?)/.test(name) || isPart(name)
/** A part of the deck (an opened list): it closes with the deck. */
const isPart = (name) => name.startsWith('deck:')

/** A place that takes the whole page: nothing of the one before it can be seen. */
export const hides = (name) => !!name && (isPage(name) || isPart(name))

/** The parts of a window's name: [area, part, group, id]. */
export const partsOf = (name) => String(name || '').split(':')

/** How many places X closes: the one on top, and all below it down to a screen or to where the path began. */
export function closing(path) {
  let left = path.length - 1
  while (left > 0 && isPart(path[left].name)) left -= 1
  while (left > 0 && !isScreen(path[left - 1].name)) left -= 1
  return path.length - left
}

/** Whether Back leads elsewhere than X: only then a window has the arrow. */
export const hasBack = (path) => path.length > 0 && closing(path) > 1

/** What opening `place` does to the path: { keep, add }: the first `keep` places stay, `add` follow. A place that is on
 *  the path already moves to its end, so going around between two windows never makes the path longer. */
export function opening(path, place) {
  if (path.at(-1)?.name === place.name) return { keep: path.length, add: [] }
  const seen = path.findIndex((p) => p.name === place.name)
  return seen < 0 ? { keep: path.length, add: [place] }
    : { keep: seen, add: [...path.slice(seen + 1), { ...place, id: path[seen].id }] }
}

/** The path the address `state` of the browser's history carries: another person's or business's path is none. */
export function pathOf(state, scope, key) {
  const kept = state?.places
  return kept?.scope === scope && Array.isArray(kept.path) ? { base: kept.base, path: kept.path } : { base: key, path: [] }
}

// The way to the Connections window, kept in this tab while the browser is on the provider's sign-in page.
const WAY = 'kalmex.places.way'
const WAY_MS = 15 * 60 * 1000
export function keepWay() {
  try { globalThis.sessionStorage.setItem(WAY, JSON.stringify({ at: Date.now(), places: globalThis.history.state?.usr?.places })) } catch { /* blocked storage: the window opens without its way back */ }
}
export function takeWay(scope) {
  try {
    const way = JSON.parse(globalThis.sessionStorage.getItem(WAY) || 'null')
    globalThis.sessionStorage.removeItem(WAY)
    return way && Date.now() - way.at < WAY_MS ? pathOf(way, scope).path : []
  } catch { return [] }
}
