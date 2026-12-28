// What waits for this person in every chat: one record for the window, with one read (GET /background/open-items) and one
// listener. The launcher, the attention line, the list and the count beside the chat all draw it; none of them reads.
// It is read when the first of them shows it, and again only when a note says that a card or an action changed, or when
// a card of it runs out.
import { createContext, createElement, useContext, useEffect, useMemo, useSyncExternalStore } from 'react'
import { useLive } from '../../live/useLive.js'
import { oneRead, whenNextRunsOut } from '../../live/oneRead.js'

const WaitingContext = createContext(null)
const EMPTY = { body: null, error: null }
const outside = { get: () => EMPTY, subscribe: () => () => {}, open() {}, reread() {}, clear() {} }

export const waitingPath = '/background/open-items'

export function createWaitingRecord(client) {
  let snapshot = EMPTY
  let revision = 0             // an answer asked for before the list was cleared is never drawn
  let current = false          // read, and every change since was read too
  let stopClock = () => {}
  const listeners = new Set()
  function show(next) {
    snapshot = next
    for (const notify of listeners) notify()
  }
  const ask = oneRead(async () => {
    const mine = revision
    stopClock()
    current = true
    try {
      const body = await client.waiting()
      if (!Array.isArray(body?.rows) || !Number.isInteger(body.count)) throw new Error()
      if (mine !== revision) return
      show({ body, error: null })
      stopClock = whenNextRunsOut(body.rows.map(item => item.expires_at).filter(Boolean), reread)
    } catch (error) {
      current = false
      const refused = [401, 403, 404].includes(error?.status)
      // what was known stays with the failure beside it, unless this person may not see it
      if (mine === revision) show({ body: refused ? null : snapshot.body, error })
      return refused
    }
  }, { wanted: () => listeners.size > 0 })
  function reread() {
    if (listeners.size) return ask()
    current = false                                // nobody shows it: the next one that does reads it
  }
  return {
    get: () => snapshot,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn) },
    /** A part that shows the list appeared. */
    open() { if (!current) ask() },
    reread,
    clear() {
      revision++
      show(EMPTY)
    },
    stop() { stopClock() },
  }
}

export function WaitingProvider({ client, children }) {
  const record = useMemo(() => (client?.waiting ? createWaitingRecord(client) : null), [client])
  useEffect(() => () => record?.stop(), [record])
  useLive(['actions.waiting', 'actions.done', 'team.members'], () => record?.reread(), () => record?.clear())
  return createElement(WaitingContext.Provider, { value: record }, children)
}

export function useWaiting() {
  const record = useContext(WaitingContext) || outside
  const snap = useSyncExternalStore(record.subscribe, record.get, outside.get)
  useEffect(() => { record.open() }, [record])
  return snap
}

export function useOtherWaiting(cid) {
  const { body } = useWaiting()
  return cid && body && !body.cut ? body.rows.filter(item => item.chat_id !== cid).length : 0
}
