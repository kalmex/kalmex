// The scenes of the cards beside the chat and of running work, as the server's frames: for besideCards.browser.test.mjs,
// which measures them and, with KALMEX_CARD_SHOTS, takes their pictures. Made-up people and businesses only.
import { ev, received, routing } from './eventFakes.mjs'

const field = (key, label, value, more = {}) => ({ key, label, value, choices: null, ...more })
export const card = (id, tool, title, fields, more = {}) => ({ action_id: id, tool, title, fields, seen: 's' + id, outside: [], always: false,
  state: 'waiting', result: null, undo: false, undone: false, by_itself: false, ...more })
export const task = (id, title, due) => card(id, 'create_task', 'Task', [field('title', 'Title', title), field('due', 'Due', due)])
const block = (id, title, when) => card(id, 'add_calendar_block', 'Calendar', [field('title', 'Title', title), field('when', 'When', when)])
export const mail = (id, text, more = {}) => card(id, more.tool || 'send_draft', 'Send an email', [field('from', 'From', 'info@corner-bakery.example'),
  field('to', 'To', more.to || 'dana.levi@flower-market.example'), field('subject', 'Subject', more.subject || 'Flowers for Friday'), field('text', 'Text', text, { long: true }),
  ...(more.files ? [field('files', 'Files', more.files)] : [])], { draft: 'd' + id, outside: more.outside || ['Dana Levi <dana.levi@flower-market.example>'] })
export const SHORT = 'Hi Dana,\n\nPlease bring the flowers on Friday at 9:00, by the back door.\n\nThank you,\nCasey'
export const LONG = 'Hi Dana,\n\n' + 'Thank you for the offer. We looked at every line of it and would like to change a few things before we say yes. '.repeat(12) + '\n\nThank you,\nCasey'

const STEPS = [['given'], ['think'], ['tool', 'web_search'], ['think'], ['tool', 'browse_page'], ['tool', 'browse_page'], ['think'], ['tool', 'calculate'], ['think']]
/** The first `count` steps of the work `id`, the last of them running. */
export const steps = (id, count) => STEPS.slice(0, count).map(([kind, name], i) => ({ type: 'step', request_id: id,
  step: { n: i + 1, kind, ...(name ? { name } : {}), state: i + 1 < count ? 'done' : 'running', round: 1 + (i >> 1), at: i * 900, ms: 900 } }))
export const job = (id, title, state = 'running') => card(id, 'start_job', 'Work in the background', [field('title', 'Title', title)], { state: 'done', job: { state } })

/** A chat of turns [id, words, cards, answer]: an answer of null is still being written. */
export function chat(...turns) {
  return turns.flatMap(([id, words, cards, answer], i) => {
    const at = 20 * i + 1
    return [received(at, id, words), ...cards.map((one, n) => ev(at + 1 + n, one.state === 'waiting' ? 'action.opened' : 'action.changed', id, one)),
      ...(answer == null ? [] : [ev(at + 16, 'request.outcome', id, { outcome: 'answer', routing: routing() }),
        ev(at + 17, 'answer.committed', id, { kind: 'answer', text: answer }), ev(at + 18, 'request.state', id, { state: 'answered' })])]
  })
}

const WEEK = ['w1', 'What do I have this week?', [], 'You have two things this week:\n\n- **Tuesday:** the oven is serviced at 8:00.\n- **Friday:** a birthday order for 40 people.']
const PRICES = 'Compare flour prices of three suppliers'
const working = count => [...chat(['q1', 'Compare the flour prices of our three suppliers and tell me who is cheapest.', [job('j1', PRICES)], 'I started. You will find the result here.']), ...steps('j1', count)]

export const SCENES = {
  'one-card': chat(WEEK, ['q1', 'Add a task to call the flower supplier tomorrow at 9.', [task('a1', 'Call the flower supplier', 'Sunday 27 Dec, 09:00')], 'The task is ready to confirm.\n\nIt is on tomorrow, at 9:00.']),
  'three-cards-three-answers': chat(
    ['q1', 'Add a task to order paper bags.', [task('a1', 'Order paper bags', 'Monday 28 Dec')], 'The task is ready to confirm.'],
    ['q2', 'Block an hour for the oven on Tuesday.', [block('a2', 'Oven service', 'Tuesday 29 Dec, 08:00 - 09:00')], 'The hour is free. It is ready to confirm.\n\nNothing else is on that morning.'],
    ['q3', 'And remind me to call the flower supplier.', [task('a3', 'Call the flower supplier', 'Sunday 27 Dec, 09:00')], 'Ready to confirm.']),
  'three-cards-one-answer': chat(WEEK, ['q1', 'Order paper bags, block an hour for the oven, and remind me to call the flower supplier.',
    [task('a1', 'Order paper bags', 'Monday 28 Dec'), block('a2', 'Oven service', 'Tuesday 29 Dec, 08:00 - 09:00'), task('a3', 'Call the flower supplier', 'Sunday 27 Dec, 09:00')],
    'All three are ready to confirm.']),
  'short-mail': chat(WEEK, ['q1', 'Answer Dana: Friday at 9, by the back door.', [mail('m1', SHORT)], 'Here is the mail to Dana. It answers the one from this morning.']),
  'long-mail': chat(WEEK, ['q1', 'Answer Dana, politely, with all our changes.', [mail('m1', LONG)], 'Here is the mail to Dana. It answers the one from this morning.']),
  'running-1-step': [...chat(WEEK).slice(0, 0), ...working(1)],
  'running-3-steps': working(3),
  'running-9-steps': working(9),
  'running-behind': [...chat(['q1', 'Which of our three suppliers is cheapest for flour?', [], null],
    ['q2', 'What day is the oven serviced?', [], 'On Tuesday 29 December, at 8:00.']), ...steps('q1', 3)],
  'cards-and-running': [...chat(['q1', 'Compare the flour prices of our three suppliers and tell me who is cheapest.', [job('j1', PRICES)], 'I started. You will find the result here.'],
    ['q2', 'Add a task to call the flower supplier tomorrow at 9.', [task('a1', 'Call the flower supplier', 'Sunday 27 Dec, 09:00')], 'The task is ready to confirm.'],
    ['q3', 'Tell Dana the flowers come on Friday at 9.', [mail('m1', SHORT)], 'Here is the mail to Dana.']), ...steps('j1', 4)],
}
