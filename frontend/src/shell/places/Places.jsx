// The one path of opened places, for the computer, the phone, the deck and the windows over the chat. Opening a window or
// a page adds it, Back takes the last one off, X closes them all down to the screen they stand on. Every place is an
// entry of the browser's own history, so the browser's Back button does the same as Back in the window.
//   const { place, path, open, back, close, leaveTo, onBack, onClose } = usePlaces()
//   open('settings:region')   a window over this screen; open('/tasks') a page; a second argument: values it starts with
//   back(values)              one place back; `values`: what that place shows now, instead of as it was left
//   close()                   everything opened, down to the screen
//   rename('/history?tab=..') the open page under another address, still the same place
//   leaveTo('/chat')          another screen; the browser's Back returns to this place as it was left
//   onBack, onClose           for a window's title bar: onBack is missing where it would lead to the same place as X
// A place is shown again as it was left: usePlaceState keeps its folds, filters and tabs, asLeft.js the scroll and the
// control that was pressed. A screen drawn without <Places> (a test, a preview) keeps its path in its own state.
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom'
import { useChatStore, useKept } from '../../hud/chat2/chatKeep.js'
import { wantsTrash } from '../../lib/chatOutcome.js'
import { closing, hasBack, hides, isPage, opening, pathOf, takeWay } from './places.js'
import { look, pressedAt, putBack } from './asLeft.js'

const Shared = createContext(null)
const PlaceId = createContext(null)
const kept = (id, name) => `place:${id}:${name}`
const newId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 8)

// addresses that open a window: a mail, a provider's sign-in, another page of the app
const DOORS = ['businesses', 'connections', 'models']
const doorIn = ({ pathname, search }) => {
  if (!/^\/(chat|deck)?$/.test(pathname)) return null
  const asked = new URLSearchParams(search)
  return DOORS.includes(asked.get('open')) ? asked.get('open') : wantsTrash(search) ? 'chats:trash' : null
}

const barOf = (path, back, close) => ({
  onBack: hasBack(path) ? () => back() : undefined,
  onClose: () => close(),
})

export function Places({ scope, children }) {
  const go = useNavigate()
  const location = useLocation()
  const kind = useNavigationType()
  const store = useChatStore()
  // a page that has just been loaded starts without windows, as it always did; the pages on the way to it stay
  const loading = useRef(true)
  const { base, path, windows } = useMemo(() => {
    const kept = pathOf(location.state, scope, location.key)
    const pages = kept.path.findLastIndex((p) => isPage(p.name)) + 1
    return loading.current ? { ...kept, path: kept.path.slice(0, pages), windows: kept.path.length - pages } : { ...kept, windows: 0 }
  }, [location, scope])
  const latest = useRef({})
  // what is open now: written at once by a press, so a second press before the screen is drawn again sees it
  const now = useRef(null)
  if (latest.current.location !== location || latest.current.scope !== scope) {
    now.current = { base, path, address: location.pathname + location.search + location.hash }
  }
  latest.current = { go, store, scope, location }
  const moving = useRef(null)          // a step back in the history that has not arrived yet: { then }
  const leftAs = useRef(new Map())     // place -> how it looked when it was left
  const pressed = useRef(null)
  const stop = useRef(null)
  const shown = useRef([])             // the path that is on the screen
  const owner = useRef(scope)          // whose places are remembered
  const guards = useRef([])
  const index = useRef(0)              // where in the browser's history the screen is
  const putting = useRef(false)        // the browser is being put back to a form that asks first

  const lay = useCallback((next, replace) => {
    const top = next.at(-1)
    now.current = { ...now.current, path: next, address: top.at }
    latest.current.go(top.at, { replace, state: { places: { scope: latest.current.scope, base: now.current.base, path: next } } })
  }, [])
  const step = useCallback((count, then) => {
    moving.current = { then }
    setTimeout((mine) => { if (moving.current === mine) moving.current = null }, 1500, moving.current)
    latest.current.go(-count)
  }, [])
  const remember = useCallback(() => {
    leftAs.current.set(now.current.path.at(-1)?.id ?? now.current.base, look(pressed.current))
  }, [])
  const open = useCallback((name, values) => {
    if (moving.current) return
    const { path: before, address } = now.current
    const place = { id: newId(), name, at: isPage(name) ? name : address }
    const { keep, add } = opening(before, place)
    if (!add.length) return
    remember()
    for (const [key, value] of Object.entries(values || {})) latest.current.store?.set(kept(place.id, key), value)
    const put = (first) => add.forEach((_, i) => lay([...before.slice(0, keep), ...add.slice(0, i + 1)], first && i === 0))
    if (keep === before.length) put(false)
    else step(before.length - keep - 1, () => put(true))
  }, [lay, remember, step])
  const back = useCallback((values) => {
    const { path: before, base: under } = now.current
    if (moving.current || !before.length) return
    const to = before.at(-2)?.id ?? under
    if (values) {
      for (const [key, value] of Object.entries(values)) latest.current.store?.set(kept(to, key), value)
      const left = leftAs.current.get(to)
      if (left) left.scroll = []
    }
    step(1)
  }, [step])
  const close = useCallback(() => {
    if (moving.current) return
    if (now.current.path.length) step(closing(now.current.path))
    else latest.current.go('/')
  }, [step])
  const leaveTo = useCallback((address) => {
    if (moving.current) return
    remember()
    latest.current.go(address)
  }, [remember])
  const rename = useCallback((address) => {
    const { path: before, base: under } = now.current
    const top = before.at(-1)
    if (top) lay([...before.slice(0, -1), { ...top, name: address, at: address }], true)
    else latest.current.go(address, { replace: true, state: { places: { scope: latest.current.scope, base: under, path: [] } } })
  }, [lay])
  /** A form with unsaved words: `ask(away)` is called instead of leaving `owner`, the place the form stands in; `away`
   *  goes where the browser's button was going. */
  const guard = useCallback((owner, ask) => {
    const mine = { owner, ask }
    guards.current.push(mine)
    return () => { guards.current = guards.current.filter((g) => g !== mine) }
  }, [])

  useLayoutEffect(() => {
    index.current = globalThis.history?.state?.idx ?? 0
    if (owner.current !== scope) { owner.current = scope; leftAs.current.clear() }
    const then = moving.current?.then
    moving.current = null
    if (then) { then(); return }
    if (!scope.endsWith(':')) {
      loading.current = false
      if (windows) { step(windows); return }
    }
    const door = scope.endsWith(':') ? null : doorIn(location)
    if (door) {
      const asked = new URLSearchParams(location.search)
      asked.delete('open'); asked.delete('trash')
      const address = location.pathname + (String(asked) && '?' + asked)
      const way = door === 'connections' ? takeWay(scope) : []
      const next = way.at(-1)?.name === door ? way : [{ id: newId(), name: door, at: address }]
      const under = isPage(next[0].name) ? address : next[0].at
      now.current = { base: newId(), path: [], address: under }
      latest.current.go(under, { replace: true, state: { places: { scope, base: now.current.base, path: [] } } })
      next.forEach((_, i) => lay(next.slice(0, i + 1)))
      return
    }
    // gone back past a place: opened again it starts new
    if (kind === 'POP') {
      for (const { id } of shown.current.filter((p) => !path.some((x) => x.id === p.id))) {
        store?.drop(kept(id, ''))
        leftAs.current.delete(id)
      }
    }
    shown.current = path
    pressed.current = null
    stop.current?.()
    stop.current = null
    const id = path.at(-1)?.id ?? base
    const left = leftAs.current.get(id)
    if (left) { leftAs.current.delete(id); stop.current = putBack(left) }
    // a new page begins at its top, also where it scrolls in the same frame as the page before
    else if (kind === 'PUSH' && hides(path.at(-1)?.name)) document.documentElement.scrollTop = 0
  }, [location, scope]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => stop.current?.(), [])

  useEffect(() => {
    const press = (event) => {
      if (event.type === 'click' || event.key === 'Enter' || event.key === ' ') pressed.current = pressedAt(event.target, pressed.current)
    }
    const pop = (event) => {
      if (putting.current) { putting.current = false; event.stopImmediatePropagation(); return }
      const form = guards.current.at(-1)
      if (!form || moving.current) return
      const state = globalThis.history.state
      const to = pathOf(state?.usr, latest.current.scope, state?.key || 'default')     // the router's name for a first entry
      if (to.base === form.owner || to.path.some((p) => p.id === form.owner)) return
      const by = Number.isInteger(state?.idx) ? index.current - state.idx : 1
      if (!by) return
      event.stopImmediatePropagation()
      putting.current = true
      globalThis.history.go(by)
      form.ask(() => step(by))
    }
    document.addEventListener('click', press, true)
    document.addEventListener('keydown', press, true)
    window.addEventListener('popstate', pop, true)
    return () => {
      document.removeEventListener('click', press, true)
      document.removeEventListener('keydown', press, true)
      window.removeEventListener('popstate', pop, true)
    }
  }, [step])

  const value = useMemo(() => ({ place: path.at(-1) || null, path, screen: path.findLast((p) => isPage(p.name))?.id ?? base,
    address: location.pathname + location.search,
    open, back, close, rename, leaveTo, guard, ...barOf(path, back, close) }), [path, base, location, open, back, close, rename, leaveTo, guard])
  return <Shared.Provider value={value}>{children}</Shared.Provider>
}

function useOwnPlaces() {
  const [path, setPath] = useState([])
  const [named, setNamed] = useState(null)
  return useMemo(() => {
    const open = (name) => setPath((p) => { const { keep, add } = opening(p, { id: newId(), name }); return [...p.slice(0, keep), ...add] })
    const back = () => setPath((p) => p.slice(0, -1))
    const close = () => setPath((p) => p.slice(0, p.length ? -closing(p) : 0))
    const rename = (address) => { if (path.length) setPath((p) => [...p.slice(0, -1), { ...p.at(-1), name: address }]); else setNamed(address) }
    const here = path.findLast((p) => isPage(p.name))?.name ?? named ?? `${globalThis.window?.location?.pathname || '/'}${globalThis.window?.location?.search || ''}`
    return { place: path.at(-1) || null, path, screen: 'own', address: here, open, back, close, rename, leaveTo: close, guard: () => () => {}, ...barOf(path, back, close) }
  }, [path, named])
}

export function usePlaces() {
  const own = useOwnPlaces()
  return useContext(Shared) || own
}

/** Everything under it keeps its state with the open window `id`; without it, with the screen or page. */
export const InPlace = ({ id, children }) => <PlaceId.Provider value={id}>{children}</PlaceId.Provider>

export function usePlaceId() {
  const { screen } = usePlaces()
  return useContext(PlaceId) ?? screen
}

/** Like useState, for what a place shows (a fold, a filter, a tab): Back finds it as it was left. */
export function usePlaceState(name, initial) {
  return useKept(kept(usePlaceId(), name), initial)
}

/** Words typed and not saved, kept while the place is open, so a form that is built again (another role) still has them.
 *  `before`: what was typed before it was built; keep(words) or keep(null) from the form's exit (useFormExit.jsx). */
export function useKeptDraft() {
  const store = useChatStore()
  const key = kept(usePlaceId(), 'draft')
  const [before] = useState(() => store?.get(key) || null)
  return { before, keep: (words) => store?.set(key, words) }
}
