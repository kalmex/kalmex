// Made-up answers of the server for the deck's tests and pictures (the contract of GET /deck/today and /deck/mails).
export const NOW = '2027-01-12T10:26:00Z'
const at = (time, day = 12) => `2027-01-${String(day).padStart(2, '0')}T${time}:00Z`
const number = (key, more) => ({ key, state: 'ok', as_of: at('10:25'), ...more })
const event = (id, title, start, end, more) => ({ kind: 'event', id, title, start, end, all_day: false, done: false, link: `https://calendar.google.com/calendar/event?eid=${id}`, ...more })
const task = (id, title, start, more) => ({ kind: 'task', id, title, start, end: null, all_day: false, done: false, link: null, ...more })

export const DAY = [
  event('e1', 'Cut the railing parts', at('08:00'), at('09:30')),
  event('e2', 'Call the school', at('11:00'), at('12:00')),
  event('e3', 'Fit the gate on Mill Lane', at('13:00'), at('15:30')),
  task('t2', 'Order the steel', at('16:00')),
]
export const FULL = { as_of: at('10:25'), timezone: 'UTC', day: DAY, numbers: [
  number('mails', { count: 7, late: 3, unread: 12 }),
  number('calendar', { count: 3, next: { title: 'Call the school', start: at('11:00') } }),
  number('tasks', { count: 5, late: 1, first_late: { id: 't1', title: 'Renew the insurance' }, next: { id: 't2', title: 'Order the steel', due_time: '16:00:00' } }),
  number('waiting', { count: 2, kinds: ['mail', 'calendar'], newest: { chat_id: 'c9', request_id: 'r9' } }),
  number('ai_cost', { today_usd: 1.18, month_usd: 21.4, limit_usd: 50 }),
] }
export const withNumbers = (changes, day = DAY) => ({ ...FULL, day, numbers: FULL.numbers.map(n => (changes[n.key] ? { key: n.key, ...changes[n.key] } : n)) })
const calm = { state: 'ok', count: 0 }
export const FIRST_DAY = withNumbers({ mails: { state: 'connect' }, calendar: { state: 'connect' }, tasks: { ...calm, late: 0 }, waiting: { ...calm, kinds: [], newest: null },
  ai_cost: { state: 'ok', today_usd: 0.04, month_usd: 0.04, limit_usd: 50 } }, [])
export const ZERO = withNumbers({ mails: { ...calm, late: 0, unread: 0 }, calendar: { ...calm, next: null }, tasks: { ...calm, late: 0 }, waiting: { ...calm, kinds: [], newest: null },
  ai_cost: { state: 'ok', today_usd: 0, month_usd: 0, limit_usd: null } }, [])
export const READING = withNumbers(Object.fromEntries(FULL.numbers.map(n => [n.key, { state: 'reading' }])), [])
export const UNKNOWN = withNumbers({ mails: { state: 'unknown' }, calendar: { state: 'unknown' } }, [task('t2', 'Order the steel', at('16:00'))])

const mail = (id, from, subject, snippet, days, received, draft = null) => ({ id, account: 'office@example.com', from, subject, snippet, received_at: received, days, late: days > 2, draft })
export const MAILS = { state: 'ok', more: false, rows: [
  mail('m1', 'Tessa', 'Railing on Mill Lane', 'Can you still fit it before the end of the month?', 4, at('09:00', 8), { state: 'waiting', chat_id: 'c1', request_id: 'r1' }),
  mail('m2', 'The school office', 'Gate for the yard', 'We need the size of the posts for the caretaker.', 3, at('09:00', 9)),
  mail('m3', 'Oakline Studio', 'Workbench frame', 'The invoice shows the old address.', 3, at('10:00', 9)),
  mail('m4', 'Ruth', 'Balcony frame', 'Is powder coating part of the price?', 1, at('12:00', 11)),
  mail('m5', 'Your steel supplier', 'Order 2208', '3 mm sheet comes a week later. Is that fine?', 1, at('15:00', 11)),
  mail('m6', 'Ben', 'Shelf brackets', 'Could we make it 60 pieces?', 0, at('08:52')),
  mail('m7', 'Kim', 'New enquiry', 'Do you also build outdoor stairs?', 0, at('09:40')),
] }

// the worst of real data: long names, a full day, more mails than the list holds, a dear day
const LONG = 'Prepare the full offer for the hospital with every drawing and the prices of three suppliers'
export const HEAVY = { ...withNumbers({
  mails: { state: 'ok', count: 50, more: true, late: null, unread: 1204, incomplete: [{ account: 'workshop@example.com', state: 'unknown' }] },
  calendar: { state: 'ok', count: 9, next: { title: LONG, start: at('11:00') } },
  tasks: { state: 'ok', count: 24, late: 12, first_late: { id: 't1', title: LONG }, next: null },
  waiting: { state: 'ok', count: 14, kinds: ['mail', 'calendar', 'cost_limit'], newest: { chat_id: 'c9', request_id: 'r9' } },
  ai_cost: { state: 'ok', today_usd: 1234.56, month_usd: 21400.4, limit_usd: 50000 },
}, [
  event('a0', 'Trade fair', at('00:00'), at('23:59'), { all_day: true }),
  event('a1', LONG, at('08:30'), at('09:00')),
  event('a2', 'Two at once', at('08:45'), at('10:00')),
  event('a3', 'Three at once', at('09:00'), at('10:00')),
  event('a4', 'Goes on now', at('10:00'), at('11:00')),
  event('a5', 'Fit the gate', at('11:00'), at('11:30')),
  event('a6', 'Straight after', at('11:30'), at('12:00')),
  event('a7', 'Evening visit to the studio', at('21:30'), at('22:30')),
  event('a8', 'Late call', at('23:15'), at('23:45')),
  task('b1', 'Order the steel', at('16:00'), { done: true }),
  task('b2', LONG, at('17:00')),
]) }
export const HEAVY_MAILS = { state: 'ok', more: true, incomplete: [{ account: 'workshop@example.com', state: 'unknown' }], rows: Array.from({ length: 50 }, (_, i) => mail(`h${i}`,
  i % 3 ? `Sender number ${i}` : 'Maximiliane Konstantinopolitanskaya-Featherstonehaugh', i % 2 ? 'Question' : LONG, LONG + '. ' + LONG, 13 - Math.floor(i / 5), at('09:00', 2))) }
