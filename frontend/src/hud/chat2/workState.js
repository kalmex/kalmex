// The ONE producer of a background job's shown state on EVERY screen that draws one (its card and its line in the chat, its
// steps, the Work window, Background work and the notice read the same table). A state word is a pure function of the job's
// recorded state, as the server's list of jobs says it (backend/services/mind/jobs.py on_screen; the card's `waiting` is
// `waiting_approval` there: requestState.js jobLife). SHOWN is the one table, plain data; which states are open is the same
// list as the server's (held equal by frontend/src/hud/work/work.test.mjs).
// Only the row models call it: requestState.js (jobLife) and hud/work/workRecord.js (each row of the one read of work,
// `row.stateWord`). Components draw `row.stateWord` and nothing else for a job's state.
// the text guard of the maintainers is the first line; the rendered-text property tests are the main guard
// (hud/chat2/stateWords.property.test.mjs for the chat, hud/work/workState.property.test.mjs for the corner, the Work window
// and Background work).
//   stateOfItem(work)  one recorded job:
//     word      the key of its state word, or null for a state the table does not know (nothing is made up)
//     chip      the kit chip state of that word
//     open      the job is not finished (it is counted as running, listed under Running, and can be stopped)
//     waiting   the job waits for the person's yes
//     cut       the job ended before its result (stopped or failed): it can go on
//     job       what the screens say of it: `card` on the card that started it, `count` in the line that counts the cards (in
//               the order `place`), `steps` under the chart of its steps, `news` in the notice when it comes to this state
const SHOWN = Object.freeze({
  running: Object.freeze({ word: 'hud.work.state.running', chip: 'info', open: true, waiting: false, cut: false,
    job: Object.freeze({ place: 1, card: 'hud.chat2.many.job.running', count: 'hud.chat2.many.count.job.running',
      steps: 'hud.flow.job.state.running', news: null }) }),
  waiting_approval: Object.freeze({ word: 'hud.work.state.waiting_approval', chip: 'needs', open: true, waiting: true, cut: false,
    job: Object.freeze({ place: 2, card: 'hud.chat2.many.job.waiting', count: 'hud.chat2.many.count.job.waiting',
      steps: 'hud.flow.job.state.running', news: 'hud.work.news.waiting_approval' }) }),
  done: Object.freeze({ word: 'hud.work.state.done', chip: 'done', open: false, waiting: false, cut: false,
    job: Object.freeze({ place: 3, card: 'hud.chat2.many.job.done', count: 'hud.chat2.many.count.job.done',
      steps: 'hud.flow.job.state.done', news: 'hud.work.news.done' }) }),
  stopped: Object.freeze({ word: 'hud.work.state.stopped', chip: 'paused', open: false, waiting: false, cut: true,
    job: Object.freeze({ place: 4, card: 'hud.work.state.stopped', count: 'hud.chat2.many.count.job.stopped',
      steps: 'hud.flow.job.state.stopped', news: 'hud.work.news.stopped' }) }),
  failed: Object.freeze({ word: 'hud.work.state.failed', chip: 'failed', open: false, waiting: false, cut: true,
    job: Object.freeze({ place: 5, card: 'hud.chat2.many.job.failed', count: 'hud.chat2.many.count.job.failed',
      steps: 'hud.flow.job.state.failed', news: 'hud.work.news.failed' }) }),
})
const UNKNOWN = Object.freeze({ word: null, chip: 'info', open: false, waiting: false, cut: false, job: null })

export function stateOfItem(work) {
  return work && typeof work.state === 'string' && Object.hasOwn(SHOWN, work.state) ? SHOWN[work.state] : UNKNOWN
}
