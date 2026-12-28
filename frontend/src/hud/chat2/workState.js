// The ONE producer of a work's shown state on EVERY screen that draws work (engineering rule 31; S18 - WORK-HANDOFF-S1-FIX
// design H1; -S1-FIX3, the row model; S18 - WORK-HANDOFF-S4: the chat's work line, the Work window, Background work and
// the corner count read the same table). A state word ("Starting", "Planning", "Working", "Stopping", "Waiting for
// approval", "Waiting for an answer", "Paused", "Done", "Stopped", "Failed") is a pure function of the recorded work
// item: its `state` and its stop flag `stopping` (kalmex_work_items.state and stop_requested_at, carried the same way by
// the chat's stream, work.state events, and by the registry's one read of work, work.items). SHOWN is the one table,
// plain data; which states are open is the same list as the registry's `open` group (stores.json work.items states,
// held equal by frontend/src/hud/work/work.test.mjs), so the corner count counts what the screens show as open.
//
// Only the row models call it: requestState.js (the chat's columnRows `row.stateWord`, workIsActive, and workStoppable for Stop's
// look in outgoing.js) and
// hud/work/workRecord.js (each row of the one read of work, `row.stateWord`). Components draw `row.stateWord` and
// nothing else for a work's state.
// tools/guards/state_words.py is the first line; the rendered-text property tests are the main guard
// (hud/chat2/stateWords.property.test.mjs for the chat, hud/work/workState.property.test.mjs for the orb, the corner,
// the Work window and Background work).
//
//   stateOfItem(work)  one recorded work item (the stream's state.work[id], or a row of the registry's read):
//     word      the key of its state word, or null for a state the table does not know (nothing is made up)
//     chip      the kit chip state of that word
//     open      the work is not finished (it is counted as running in the corner, listed under Running)
//     stoppable open and not already asked to stop
//     stopping  open and the record carries the stop request: `word` is "Stopping"
//     titled    the chat's work line names the work's title after the word
//     busy      the work is doing something now (starting, planning, working; not stopping): the orb reads
//     waiting   the work waits for the person (an approval or an answer): the orb waits
// control   the control its author answers that wait with (S14 - PLAN-WAITING-STATES, the one table of a waiting
//               work's control, the same as the registry's stores.json work.items `waits`, held equal by
//               hud/work/waitControls.test.mjs): 'decide' (Approve and Refuse of the plan that waits), 'answer' (each
//               open need of that plan as its question with an answer field and Pick for me), else null. The chat's
//               plan card and the jobs panel offer it to the work's author, the lamp lights "needs you" only for it,
//               and anyone else reads that it waits for the person who asked
//     done      the work ended with its result
//     cut       the work ended before its result (stopped or failed): what it found so far can be read, a job can go on
//     job       what the screens say of a background job in this state (a job is a work item: hud/work lists it), or null:
//               `card` on the card that started it, `count` in the line that counts the cards (in the order `place`),
//               `steps` under the chart of its steps, `news` in the notice when it comes to this state
//
//   stateOf(state, rid)  the chat's row for request `rid` of the stream state (requestState.js):
//     line      the work line's word while the work is open, not stopping and its request has no answer, else null
//     stopping  "Stopping" instead of `line` while the record carries the stop request, else null
//     titled    the line names the work's title (and its step)
//     stopped   "Stopped", only when the record says the work stopped
const SHOWN = Object.freeze({
  queued: Object.freeze({ word: 'hud.work.state.queued', chip: 'info', open: true, titled: true, busy: true, waiting: false }),
  planning: Object.freeze({ word: 'hud.work.state.planning', chip: 'info', open: true, titled: true, busy: true, waiting: false }),
  running: Object.freeze({ word: 'hud.work.state.running', chip: 'info', open: true, titled: true, busy: true, waiting: false,
    job: Object.freeze({ place: 1, card: 'hud.chat2.many.job.running', count: 'hud.chat2.many.count.job.running',
      steps: 'hud.flow.job.state.running', news: null }) }),
  waiting_approval: Object.freeze({ word: 'hud.work.state.waiting_approval', chip: 'needs', open: true, titled: false, busy: false,
    waiting: true, control: 'decide',
    job: Object.freeze({ place: 2, card: 'hud.chat2.many.job.waiting', count: 'hud.chat2.many.count.job.waiting',
      steps: 'hud.flow.job.state.running', news: 'hud.work.news.waiting_approval' }) }),
  waiting_info: Object.freeze({ word: 'hud.work.state.waiting_info', chip: 'needs', open: true, titled: false, busy: false,
    waiting: true, control: 'answer' }),
  paused: Object.freeze({ word: 'hud.work.state.paused', chip: 'paused', open: true, titled: true, busy: false, waiting: false }),
  done: Object.freeze({ word: 'hud.work.state.done', mailWord: 'hud.work.mailFinished', chip: 'done', open: false, titled: false, busy: false, waiting: false, done: true,
    job: Object.freeze({ place: 3, card: 'hud.chat2.many.job.done', count: 'hud.chat2.many.count.job.done',
      steps: 'hud.flow.job.state.done', news: 'hud.work.news.done' }) }),
  stopped: Object.freeze({ word: 'hud.work.state.stopped', chip: 'paused', open: false, titled: false, busy: false, waiting: false, cut: true,
    job: Object.freeze({ place: 4, card: 'hud.work.state.stopped', count: 'hud.chat2.many.count.job.stopped',
      steps: 'hud.flow.job.state.stopped', news: 'hud.work.news.stopped' }) }),
  failed: Object.freeze({ word: 'hud.work.state.failed', chip: 'failed', open: false, titled: false, busy: false, waiting: false, cut: true,
    job: Object.freeze({ place: 5, card: 'hud.chat2.many.job.failed', count: 'hud.chat2.many.count.job.failed',
      steps: 'hud.flow.job.state.failed', news: 'hud.work.news.failed' }) }),
})
const STOPPING = Object.freeze({ word: 'hud.work.state.stopping', chip: 'paused', open: true, titled: true, busy: false,
  waiting: false })
const UNKNOWN = Object.freeze({ word: null, chip: 'info', open: false, titled: false, busy: false, waiting: false })
const REQUEST_ENDED = Object.freeze(['done', 'stopped', 'failed'])
const NONE = Object.freeze({ line: null, titled: false, stopping: null, stopped: null })

export function stateOfItem(work) {
  const row = work && typeof work.state === 'string' && Object.hasOwn(SHOWN, work.state) ? SHOWN[work.state] : UNKNOWN
  const stopping = row.open && work.stopping === true
  const shown = stopping ? STOPPING : row
  return Object.freeze({ word: shown.word, mailWord: shown.mailWord, chip: shown.chip, open: row.open, stoppable: row.open && !stopping,
    stopping, titled: shown.titled, busy: shown.busy, waiting: shown.waiting, control: (!stopping && row.control) || null,
    done: !!row.done, cut: !!row.cut, job: row.job || null })
}

export function stateOf(state, rid) {
  const req = state && state.requests && Object.hasOwn(state.requests, rid) ? state.requests[rid] : null
  const work = req && req.workItemId && state.work && Object.hasOwn(state.work, req.workItemId)
    ? state.work[req.workItemId] : null
  if (!req || !work) return NONE
  const item = stateOfItem(work)
  const stopped = work.state === 'stopped' ? item.word : null
  const active = item.open && !req.answer && !REQUEST_ENDED.includes(req.state)
  if (!active) return { ...NONE, stopped }
  return { line: item.stopping ? null : item.word, titled: item.titled,
    stopping: item.stopping ? item.word : null, stopped }
}
