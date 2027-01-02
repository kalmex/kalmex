// The one home of what a person is doing in the chat (the words being typed, the files
// attached, the result opened, the place read in the transcript, the open model menu, the answers given in an open
// card), outside both layouts. The computer's HUD (HudScreen.jsx) and the phone page (PhoneChat.jsx) each draw their
// own chat screen, and the app swaps one for the other when the window crosses the phone switch (shell/phone.js PHONE,
// on either axis) or when the route changes; each screen reads and writes this store, so the swap keeps all of it.
// The store lives in the shell, above the routes (shell/App.jsx `ChatKeepScope`), one per signed-in person and open
// business: a new person or business starts empty, so nothing typed for one business shows in another. It is held in
// memory except for a one-use version transfer; nothing in it is sent anywhere. A screen drawn without a store (a test
// that renders the screen alone) keeps the same values in its own state, as before.
import { createContext, createElement, useCallback, useContext, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'

/** A store of named values with one listener list (useSyncExternalStore re-draws only the parts whose value changed). */
export function createChatKeep(initial = {}) {
  const values = new Map(Object.entries(initial))
  const listeners = new Set()
  // Only a deliberate version reload transfers writing, never files or transcript data.
  return {
    writing() {
      const entries = [...values].filter(([key, value]) => key.startsWith('writing:') && value)
      const drafts = entries.filter(([, value]) => value.draft).map(([key, value]) => [key, { draft: value.draft }])
      if (values.get('draft')) drafts.push(['draft', values.get('draft')], ['draftChat', values.get('draftChat')])
      return { drafts, attached: [...values].some(([key, value]) => key.startsWith('pictures:') && value?.length),
        // the words of a form that was left open, and answers picked but not sent: they do not go along
        forms: [...values].some(([key, value]) => value && (/^place:.*:draft$/.test(key)
          || /^ask:.*:given$/.test(key) && Object.keys(value).length && !values.get(key.replace(/given$/, 'sent')))) }
    },
    has: (name) => values.has(name),
    get: (name) => values.get(name),
    set(name, value) {
      if (values.has(name) && Object.is(values.get(name), value)) return
      values.set(name, value)
      for (const listener of [...listeners]) listener()
    },
    /** Forget every value whose name starts with `prefix`; nothing on the screen reads it any more. */
    drop(prefix) { for (const name of [...values.keys()]) if (name.startsWith(prefix)) values.delete(name) },
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
  }
}

const Keep = createContext(null)
export const useChatStore = () => useContext(Keep)
const transfer = 'kalmex.update.writing'

export function transferDrafts(scope, drafts) {
  sessionStorage.setItem(transfer, JSON.stringify({ scope, drafts, at: Date.now() }))
}

function restore(scope) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(transfer))
    if (saved?.scope === scope && Date.now() - saved.at < 120000) return Object.fromEntries(saved.drafts)
  } catch { /* Storage can be unavailable. */ }
  return {}
}

/** The store for everything under it, new whenever `scope` (the person and the business) changes; `initial` only for a
 *  test page that draws a screen as it is mid-way (files already attached). */
export function ChatKeep({ scope = '', initial, children }) {
  const held = useRef(null)
  if (!held.current || held.current.scope !== scope) held.current = { scope, store: createChatKeep(initial || restore(scope)) }
  useLayoutEffect(() => {
    if (scope && !scope.startsWith(':') && !scope.endsWith(':')) {
      try { sessionStorage.removeItem(transfer) } catch { /* storage disabled */ }
    }
  }, [scope])
  return createElement(Keep.Provider, { value: held.current.store }, children)
}

const NO_SUBSCRIBE = () => () => {}

/** Like useState, but the value lives in the chat's store under `name` (the same name in both layouts), so it outlives
 *  the screen that set it. `initial` is the value before anything was kept (a function is called once). */
export function useKept(name, initial) {
  const store = useContext(Keep)
  const first = useRef(null)
  if (first.current === null) first.current = { value: typeof initial === 'function' ? initial() : initial }
  const [own, setOwn] = useState(first.current.value)
  const read = () => (store ? (store.has(name) ? store.get(name) : first.current.value) : own)
  const value = useSyncExternalStore(store ? store.subscribe : NO_SUBSCRIBE, read, read)
  const set = useCallback((next) => {
    if (!store) { setOwn(next); return }
    const now = store.has(name) ? store.get(name) : first.current.value
    store.set(name, typeof next === 'function' ? next(now) : next)
  }, [store, name])
  return [value, set]
}

// A new conversation must never inherit a draft or send another chat's files.
// Keep unfinished writing in this workspace's in-memory store for a return visit.
// `leaving`: New chat was pressed and its chat is not there yet. The box is the new chat's from that moment, so what is
// typed meanwhile goes with it; if no chat could be made, it stands under what the old chat's box held.
const COMING = 'coming'
export function useChatDraftScope(cid, leaving = false) {
  const store = useContext(Keep)
  useLayoutEffect(() => {
    if (!store || (!cid && !leaving)) return
    const previous = store.get('draftChat')
    if (previous === COMING && cid) {
      const kept = store.get('writing:' + cid)?.draft
      if (kept) store.set('draft', [kept, store.get('draft')].filter(Boolean).join('\n'))
    } else if (previous && previous !== (cid || COMING)) {
      const draft = store.get('draft')
      store.set('writing:' + previous, draft ? { draft } : null)
      const saved = store.get('writing:' + cid)
      store.set('draft', saved?.draft || '')
      store.set('opened', null)
      store.set('modelMenu', false)
    }
    store.set('draftChat', cid || COMING)
  }, [store, cid, leaving])
}
