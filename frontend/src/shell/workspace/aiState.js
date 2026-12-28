// The one state of a business's AI, as the server says it (GET /ai/state, S10.33 part E3): works | no_key | key_rejected |
// no_credit | not_tried, whether this person may add a key, and what a local model does. Every screen reads this; none
// works it out. The window holds it once, however many screens show it, with one read. It is read when the first of them
// appears and again only when it changed: a note of the live line says that a key, what a call said of it, or the local
// model changed (stores.json connections.keys), a tab says what the person did there (tellTabs).
import { useEffect, useSyncExternalStore } from 'react'
import { oneRead } from '../../live/oneRead.js'
import { onAnyTab, tellTabs } from '../../lib/tabs.js'

const CHANGED = 'kalmex-ai-changed'    // the person saved a key or a model, in this tab or another
const NOTED = 'kalmex-ai-noted'        // the live line says so
const FAILED_MS = 20000         // a state that could not be read is asked for again
const CHECKING_MS = 3000        // while a model check runs, its progress is read this often (S10.33 E8)

export function watchAiChanges(read) {
  if (typeof window === 'undefined') return () => {}
  const off = onAnyTab(CHANGED, read)
  const noted = () => read()
  window.addEventListener(NOTED, noted)
  return () => { off(); window.removeEventListener(NOTED, noted) }
}

/** Tell the other tabs (and this one) that a key was saved or removed: they read the state again. */
export const announceAiChange = () => tellTabs(CHANGED)

/** The live line says that the AI of the business changed: every reader in this tab asks again. */
export function readAiAgain() {
  window.dispatchEvent(new Event(NOTED))
}

// The model check is not a work: the server's word for how far it is (`state`: running, done, failed, stopped, interrupted) is read
// here as `phase`, so the screens never mistake it for a work's state.
export const withPhase = (v) => (v && v.check ? { ...v, check: { ...v.check, phase: v.check.state } } : v)

function createAiState(backend) {
  let state = null
  let current = false          // read, and every change since was read too
  let timer
  const listeners = new Set()
  const ask = oneRead(async () => {
    clearTimeout(timer)
    let next = 0
    try {
      state = withPhase(await backend.json('/ai/state'))
      current = true
      if (state?.check?.phase === 'running') next = CHECKING_MS
      for (const tell of [...listeners]) tell()
    } catch {                  // the last recorded state stays; a refusal is told to the whole window by the backend client
      current = false
      next = FAILED_MS
    }
    if (next && listeners.size) timer = setTimeout(ask, next)
  })
  watchAiChanges(() => { current = false; if (listeners.size) ask() })
  return {
    get: () => state,
    subscribe(fn) {
      listeners.add(fn)
      return () => {
        listeners.delete(fn)
        if (listeners.size) return
        clearTimeout(timer)
        if (state?.check?.phase === 'running') current = false
      }
    },
    open(fresh) { if (fresh || !current) ask() },
  }
}

const NONE = { get: () => null, subscribe: () => () => {}, open() {} }
const states = new WeakMap()   // backend -> business -> its state

function storeOf(backend, workspaceId) {
  if (!backend || !workspaceId) return NONE
  if (!states.has(backend)) states.set(backend, new Map())
  const mine = states.get(backend)
  if (!mine.has(workspaceId)) mine.set(workspaceId, createAiState(backend))
  return mine.get(workspaceId)
}

/** The state of the open business's AI, null until read. `fresh`: the person opened the place where it is changed, so it
 *  is read once more there (the time of the last good call is in no note). */
export function useAiState(backend, workspaceId, { fresh = false } = {}) {
  const store = storeOf(backend, workspaceId)
  const state = useSyncExternalStore(store.subscribe, store.get, store.get)
  useEffect(() => { store.open(fresh) }, [store, fresh])
  return state
}

/** The words key of the Overview line for a state, or '' when no line is shown. A member who may not add keys reads
 *  "ask the owner" (no button). A local model that works for everything and nothing else says what still needs a key. */
export function lineKey(state) {
  if (!state) return ''
  const own = state.can_add_key
  if (state.state === 'works') return state.local_only ? (own ? 'hud.ai.line.localOnly' : 'hud.ai.line.localOnlyMember') : ''
  if (state.state === 'no_key') return own ? 'hud.ai.line.noKey' : 'hud.ai.line.noKeyMember'
  if (state.state === 'key_rejected') return own ? 'hud.ai.line.rejected' : 'hud.ai.line.rejectedMember'
  if (state.state === 'no_credit') return own ? 'hud.ai.line.noCredit' : 'hud.ai.line.noCreditMember'
  return ''
}
