// The ONE read of work on the screen (S18 - WORK-HANDOFF-S4, design Part 3 (c); registry slice 2's work.items): the Work
// window, Background work and WorkNews draw the same answer of GET /background/jobs (the registry's
// read, services/registry/reads.py work_items `screen`), never a read each. One record per person and business,
// provided by WorkspaceProvider, which listens for all of them: it is read when the first part shows it and again when a
// note says that a job changed, one read at a time. A change of who may see it clears what is shown at once, before the
// next answer, and an answer of an earlier read is never drawn after it.
//
// The row model of the windows: each row is the item as the read gave it, with `stateWord` = workState.js stateOfItem of
// THAT item (the one table every screen draws a work's state from, the chat's work line included); the snapshot and its
// rows are frozen. The corner counts waiting requests separately from the `running` jobs.
//
//   <WorkRecordProvider client={createWorkClient({ backend })}>...</WorkRecordProvider>
//   const work = useWorkRecord()   -> { got, problem, reread, stop }
//     got      null before the first answer (and after an access change), else { items, running, cut, scope }
//     problem  the failure of the newest read ({ status, code }), or null
import { createContext, createElement, useContext, useEffect, useMemo, useSyncExternalStore } from 'react'
import { stateOfItem } from '../chat2/workState.js'
import { useLive } from '../../live/useLive.js'
import { oneRead } from '../../live/oneRead.js'
import { WaitingProvider } from './waiting.js'

const WorkRecordContext = createContext(null)
const EMPTY = Object.freeze({ got: null, problem: null })

const rowOf = (item) => Object.freeze({ ...item, stateWord: stateOfItem(item) })

/** What a job's change to its state now says (the key of the notice, the table's), or null when it says nothing: a job
 *  that stopped and left no answer was stopped by the person. */
export const newsOf = (row) => (row.state === 'stopped' && !row.answer ? null : row.stateWord.job?.news || null)

/** The read's answer as the screens draw it: rows with their state words, the open ones and the finished ones by
 *  those words (the table's `open`, never a list of a screen), frozen. */
export function shownOf(body) {
  const items = Array.isArray(body && body.items) ? body.items.map(rowOf) : []
  return Object.freeze({ items: Object.freeze(items), open: Object.freeze(items.filter(row => row.stateWord.open)),
    finished: Object.freeze(items.filter(row => !row.stateWord.open)),
    running: Number.isInteger(body && body.running) ? body.running : null,
    cut: !!(body && body.cut), scope: (body && body.scope) || null })
}

/** One record of the work of a business over its client (a store: get, subscribe, open, reread, accessChanged). */
export function createWorkRecord(client) {
  let snap = EMPTY
  let turn = 0                 // an answer asked for before the list was cleared is never drawn
  let known = false            // read once: from then on the notes keep it
  const subs = new Set()
  function notUpdated(body) {
    // Retain the last recorded states, never a stale amount or permission to act.
    const source = body || snap.got
    const missing = body?.unavailable
    const got = source && shownOf({ ...source, items: source.items.map(row => ({
      ...row,
      ...(!body || missing.includes('costs') ? { cost_usd: undefined, budget_usd: undefined, open: undefined } : {}),
      ...(!body ? { can_stop: false } : {}),
    })) })
    set({ got, stale: true, problem: null })
  }
  const set = (next) => { snap = Object.freeze(next); for (const f of [...subs]) f() }
  const reread = oneRead(async () => {
    const mine = turn
    known = true
    try {
      const body = await client.items()
      if (mine !== turn) return
      if (!Array.isArray(body?.items) || body.unavailable?.includes('items')) { notUpdated(null); return false }
      if (body.unavailable?.length) { notUpdated(body); return false }
      set({ got: shownOf(body), problem: null })
    } catch (e) {
      if (mine !== turn) return
      const problem = Object.freeze({ status: e && e.status, code: (e && e.code) || '' })
      if (!problem.status || problem.status === 429 || problem.status >= 500) { notUpdated(null); return false }
      set({ got: null, problem })
    }
  }, { wanted: () => subs.size > 0 })
  function accessChanged() {
    turn += 1
    set({ got: null, problem: null })
    return reread()
  }
  return {
    get: () => snap,
    subscribe(f) { subs.add(f); return () => subs.delete(f) },
    /** A part that needs the work appeared: what the notes keep current is not read again for it. */
    open() { if (!known || snap.stale || snap.problem) reread() },
    reread, accessChanged,
    stop: (...args) => client.stop(...args),
  }
}

export function WorkRecordProvider({ client, children }) {
  const record = useMemo(() => (client ? createWorkRecord(client) : null), [client])
  useLive(['work.items'], () => record?.reread())
  useLive(['team.members'], () => record?.accessChanged())
  return createElement(WorkRecordContext.Provider, { value: record }, createElement(WaitingProvider, { client }, children))
}

const NO_BUSINESS = async () => { throw Object.assign(new Error('no business'), { status: 0 }) }
const NOTHING = Object.freeze({ ...EMPTY, reread() {}, stop: NO_BUSINESS })

const emptySnapshot = () => EMPTY
const noSubscription = () => () => {}

/** The one record of work, current.
 *  `rows`: the part shows the rows themselves, opened by the person. What a running job has cost by now is in no note, so
 *  it reads them once more when it opens. */
export function useWorkRecord({ rows = false } = {}) {
  const record = useContext(WorkRecordContext)
  const snap = useSyncExternalStore(record?.subscribe || noSubscription, record?.get || emptySnapshot, emptySnapshot)
  useEffect(() => { if (rows) record?.reread(); else record?.open() }, [record, rows])
  return useMemo(() => (record ? { ...snap, reread: record.reread, stop: record.stop } : NOTHING), [record, snap])
}
