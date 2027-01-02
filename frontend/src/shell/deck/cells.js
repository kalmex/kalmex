// What one number of the command deck says: its figure, its one line and the words of its press. No drawing here.
import { formatTime, LANGUAGE } from '../../lib/format.js'
import { cost } from '../workspace/usageCost.js'

const ICONS = { mails: 'mail', calendar: 'calendar', tasks: 'tasks', waiting: 'check', ai_cost: 'usage' }
const ASKS = ['mail', 'calendar', 'task', 'customer', 'fact', 'job', 'link', 'question', 'cost_limit', 'not_confirmed']
const capital = words => words.charAt(0).toLocaleUpperCase(LANGUAGE) + words.slice(1)
const clock = time => String(time || '').slice(0, 5)

/** "A mail and a calendar entry" where the kinds are all there is; the kinds alone where more of them wait. */
function kindsLine(t, kinds, count) {
  const known = kinds.map(kind => (ASKS.includes(kind) ? kind : 'other'))
  const names = [...new Set(known)]
  if (known.length !== count || names.length !== count) return capital(names.map(kind => t(`deck.ask.${kind}`)).join(', '))
  return capital(new Intl.ListFormat(LANGUAGE, { type: 'conjunction' }).format(names.map(kind => t(`deck.ask.one.${kind}`))))
}

/** -> { key, icon, label, wait, figure, calm, lead, name, line, press, arrow, go, tone }
 *  lead: the part of the line that is late; name: somebody's own words in it (cut at its end when it is too long);
 *  go: what a press does ('again', 'connect', or the number's own); no `press`: nothing to press */
export function cellOf(n, t, day = []) {
  const cell = { key: n.key, icon: ICONS[n.key], label: t(`deck.number.${n.key}`), go: n.key, arrow: 'forward' }
  if (n.state === 'reading') return { ...cell, wait: true }
  if (n.state === 'connect') return { ...cell, off: true, press: t('deck.connect'), arrow: 'plus', go: 'connect' }
  if (n.state !== 'ok') return { ...cell, word: t('deck.notRead'), press: t('deck.again'), arrow: 'reload', go: 'again' }
  // "at least": more mails than are read, or an account of several that could not be read
  const count = n.count, least = n.more || n.incomplete?.length ? '+' : ''
  if (n.key === 'mails') {
    if (!count) return { ...cell, figure: 0, calm: true, line: t('deck.mails.none') }
    return { ...cell, figure: count + least, tone: n.late ? 'late' : '', press: t('deck.mails.go', { count }),
      ...(n.late ? { lead: t('deck.mails.late', { count: n.late }) } : { line: n.unread ? t('deck.mails.unread', { count: n.unread }) : '' }) }
  }
  if (n.key === 'calendar') {
    if (!count) return { ...cell, figure: 0, calm: true, line: t('deck.calendar.none') }
    const whole = day.find(e => e.kind === 'event' && e.all_day)
    return { ...cell, figure: count + least, press: t('deck.calendar.go'),
      ...(n.next ? { line: t('deck.next'), name: n.next.title, time: formatTime(n.next.start) }
        : whole ? { line: t('deck.allDayIs'), name: whole.title } : { line: t('deck.calendar.over') }) }
  }
  if (n.key === 'tasks') {
    if (!count && !n.late) return { ...cell, figure: 0, calm: true, line: t('deck.tasks.none') }
    if (n.late) return { ...cell, figure: count, calm: !count, tone: 'late', task: n.first_late?.id, lead: t('deck.tasks.late', { count: n.late }), name: n.first_late?.title,
      press: t('deck.tasks.goLate', { count: n.late }) }
    return { ...cell, figure: count, task: n.next?.id, press: t('deck.tasks.go'),
      ...(n.next ? { line: t('deck.next'), name: n.next.title, time: clock(n.next.due_time) } : {}) }
  }
  if (n.key === 'waiting') {
    if (!count) return { ...cell, figure: 0, calm: true, line: t('deck.waiting.none') }
    return { ...cell, figure: count, tone: 'waits', line: kindsLine(t, n.kinds || [], count), press: t('deck.waiting.go', { count }), newest: n.newest }
  }
  const spent = cost(n.month_usd, 'USD')
  return { ...cell, figure: cost(n.today_usd, 'USD'), calm: !n.today_usd,
    line: n.limit_usd ? t('deck.cost.ofLimit', { spent, limit: cost(n.limit_usd, 'USD').replace(/[.,]00(?!\d)/, '') }) : t('deck.cost.month', { spent }),
    // with nothing spent today the month still has something to look at
    press: n.today_usd || n.month_usd ? t('deck.cost.go') : undefined }
}
