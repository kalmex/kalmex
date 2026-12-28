// What the command deck shows: the five numbers with the day (GET /deck/today) and the mails that wait (GET /deck/mails).
// One store per person and business keeps the last answer, so the deck opened again stands at once and new numbers only
// change the figures. A number the server could not read says so (state "unknown"); it is never drawn as 0.
import { useEffect, useMemo, useSyncExternalStore } from 'react'
import { oneRead } from '../../live/oneRead.js'
import { useLive } from '../../live/useLive.js'

export const KEYS = ['mails', 'calendar', 'tasks', 'waiting', 'ai_cost']
const FAST_MS = 2000            // a number is on its way, or a reply is being written ...
const FAST_FOR_MS = 30000       // ... for the first half minute; a big mailbox takes minutes, then calmly
const CALM_MS = 30000
const SPREAD_MS = 2000          // after a live note: several people's decks do not ask in the same instant
const SOON_MS = 6000            // the server reads an old number again behind its answer
const SLOW_MS = 60000
const OLD_MS = 5 * 60 * 1000
const SOON_TRIES = 3

const all = state => ({ numbers: KEYS.map(key => ({ key, state })), day: [] })
const isOld = today => today.numbers.some(n => n.as_of && Date.now() - Date.parse(n.as_of) > OLD_MS)

export function createDeckStore(backend) {
  let state = { today: all('reading'), mails: { state: 'reading', rows: [] }, busy: new Map(), later: new Map() }
  const listeners = new Set()
  let readers = 0               // open lists of mails
  let timer, noteTimer, tries = 0, fastFrom = 0
  const set = change => { state = { ...state, ...change }; for (const tell of [...listeners]) tell() }
  const shown = () => listeners.size > 0

  const readToday = oneRead(async () => {
    try { set({ today: await backend.json('/deck/today') }) } catch {
      // the last numbers stay; without any, none of them could be read
      if (state.today.numbers.every(n => n.state === 'reading')) set({ today: all('unknown') })
    }
    plan()
  })
  const readMails = oneRead(async () => {
    try {
      const mails = await backend.json('/deck/mails')
      const found = new Set(mails.rows.map(row => row.id))
      // a mail put off here keeps its place, with the way back, until the list is closed
      const rows = [...mails.rows]
      state.mails.rows.forEach((row, at) => { if (state.later.has(row.id) && !found.has(row.id)) rows.splice(Math.min(at, rows.length), 0, row) })
      set({ mails: { ...mails, rows } })
    } catch {
      if (state.mails.state !== 'ok') set({ mails: { state: 'unknown', rows: [] } })
    }
    plan()
  })

  function plan() {
    clearTimeout(timer)
    if (!shown()) return
    const { today, mails } = state
    const writing = readers > 0 && (mails.state === 'reading' || mails.rows.some(row => row.draft?.state === 'writing'))
    let wait = SLOW_MS
    if (writing || today.numbers.some(n => n.state === 'reading')) {
      fastFrom ||= Date.now()
      wait = Date.now() - fastFrom < FAST_FOR_MS ? FAST_MS : CALM_MS
    } else fastFrom = 0
    if (wait !== SLOW_MS) tries = 0
    else if (isOld(today)) { if (tries++ < SOON_TRIES) wait = SOON_MS } else tries = 0
    timer = setTimeout(() => { if (globalThis.document?.hidden) plan(); else read() }, wait)
    timer.unref?.()
  }
  function read() { readToday(); if (readers) readMails() }

  const busy = (id, word) => { const next = new Map(state.busy); if (word) next.set(id, word); else next.delete(id); set({ busy: next }) }
  const later = (id, on) => { const next = new Map(state.later); if (on) next.set(id, true); else next.delete(id); set({ later: next }) }
  // answered or archived meanwhile: no fault, the list is read again and the mail is gone from it
  const gone = error => { if (error?.status !== 404) return false; readMails(); readToday(); return true }
  const path = (id, end) => `/deck/mails/${encodeURIComponent(id)}/${end}`

  return {
    get: () => state,
    subscribe(fn) {
      listeners.add(fn)
      return () => { listeners.delete(fn); if (!shown()) { clearTimeout(timer); clearTimeout(noteTimer); noteTimer = null } }
    },
    read,
    noted() {
      noteTimer ??= setTimeout(() => { noteTimer = null; if (shown()) read() }, Math.random() * SPREAD_MS)
    },
    again() {
      set({ today: { ...state.today, numbers: state.today.numbers.map(n => (n.state === 'unknown' ? { key: n.key, state: 'reading' } : n)) } })
      return readToday()
    },
    mailsAgain() { set({ mails: { state: 'reading', rows: [] } }); return readMails() },
    openMails() {
      readers += 1
      readMails()
      return () => { readers -= 1; if (!readers) set({ later: new Map(), mails: { ...state.mails, rows: state.mails.rows.filter(row => !state.later.has(row.id)) } }) }
    },
    /** Starts the reply in the chat. -> whether it started; the error is the caller's to word */
    async draft(id) {
      busy(id, 'starting')
      try {
        const draft = await backend.json(path(id, 'draft'), { method: 'POST' })
        set({ mails: { ...state.mails, rows: state.mails.rows.map(row => (row.id === id ? { ...row, draft: { state: 'writing', ...draft } } : row)) } })
        busy(id)
        fastFrom = 0
        plan()
        return null
      } catch (error) {
        if (gone(error)) { busy(id); return null }
        busy(id, 'failed')
        return error
      }
    },
    async later(id) {
      later(id, true)
      try { await backend.json(path(id, 'later'), { method: 'POST' }); readToday(); return null } catch (error) { later(id, false); return gone(error) ? null : error }
    },
    async undoLater(id) {
      later(id, false)
      try { await backend.json(path(id, 'later'), { method: 'DELETE' }); readToday(); return null } catch (error) { later(id, true); return error }
    },
  }
}

// one person in one business at a time: the numbers of another one never show
let kept = { backend: null, scope: null, store: null }
export function deckStore(backend, scope) {
  if (kept.backend !== backend || kept.scope !== scope) kept = { backend, scope, store: createDeckStore(backend) }
  return kept.store
}

export function useDeck(backend, scope) {
  const store = useMemo(() => deckStore(backend, scope), [backend, scope])
  const state = useSyncExternalStore(store.subscribe, store.get, store.get)
  useEffect(() => {
    store.read()
    const seen = () => { if (!document.hidden) store.read() }
    document.addEventListener('visibilitychange', seen)
    return () => document.removeEventListener('visibilitychange', seen)
  }, [store])
  useLive(['deck.reads', 'actions.waiting', 'actions.done', 'costs.charges', 'costs.cap'], store.noted)
  return { store, ...state }
}
