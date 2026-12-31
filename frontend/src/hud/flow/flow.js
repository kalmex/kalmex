// How an answer was made, as plain data for the screen: the server's steps (backend services/mind/flow.py) to the rows
// of the kit's FlowChart, to the lines of one opened step, and to a text a person can copy. No drawing here.
import { formatMoneyByKind } from '../../lib/format.js'
import { modelName } from '../chat/models.js'
import { jobLife, startedJob } from '../chat2/requestState.js'

const ICONS = {
  asked: 'chat', goal: 'tasks', again: 'reload', given: 'folder', think: 'brain', said: 'talk', answer: 'check', own: 'check',
  search_mail: 'mail', read_mail: 'mail', write_draft: 'mail', save_draft: 'mail', send_draft: 'mail',
  get_calendar: 'clock', add_calendar_block: 'clock', get_tasks: 'tasks', save_task: 'tasks',
  find_customers: 'team', save_customer: 'team', remember: 'save', forget: 'trash', calculate: 'usage', get_weather: 'sun',
  web_search: 'globe', browse_page: 'link', read_file: 'attach', create_document: 'copy', create_picture: 'camera', today: 'tasks', action_log: 'history',
  job: 'reload', kalmex_help: 'settings', ask_choices: 'talk', close_card: 'check',
}
const CARD = { waiting: 'waiting', done: 'done', rejected: 'stopped', failed: 'failed', unsure: 'failed' }

export const seconds = (t, ms) => {
  const s = Math.max(0, ms || 0) / 1000
  if (s >= 60) return t('hud.flow.minutes', { min: Math.floor(s / 60), s: Math.floor(s % 60) })
  if (ms != null && s < 0.05) return t('hud.flow.blink')
  return t('hud.flow.seconds', { s: s < 10 ? s.toFixed(1) : String(Math.round(s)) })
}
export const money = (t, usd) => formatMoneyByKind('cost', usd, 'USD', { under: floor => t('ws.why.under', { amount: floor }) })
const asItIs = (name) => ({ defaultValue: String(name || '').replace(/_/g, ' ') })
/** The cost of an answer in words. A line of Kalmex itself used no AI, so nothing is waited for. */
export const costOf = (t, record) => {
  const alone = record.steps?.some(s => s.kind === 'own') && !record.steps.some(s => s.kind === 'think')
  const usd = record.cost_usd ?? (alone ? 0 : null)
  return usd != null ? money(t, usd) : t('hud.flow.costOpen')
}
export const toolName = (t, name) => t(`hud.flow.tool.${name}`, asItIs(name))
export const keyName = (t, name) => t(`hud.flow.key.${name}`, asItIs(name))

/** A step's own state (its frames and its record say it, backend flow.py): no other part of the screen reads it. */
export const isRunning = (step) => step.state === 'running'
export const isAnswered = (step) => step?.kind === 'answer' && step.state === 'done'

const inOrder = (byNumber) => Object.values(byNumber || {}).sort((a, b) => a.n - b.n)
/** The newest steps of one answer by number, from the live frames; what still runs when the answer is there has ended. */
export const liveSteps = (byNumber, over) => inOrder(byNumber).map(s => (over && isRunning(s) ? { ...s, state: 'done' } : s))

/** A job's steps: the kept ones, and over them what its live frames say while it works. What ran before a job was taken
 *  up again was stopped there, also when this screen missed the frame that said so. */
export function jobSteps(record, byNumber) {
  if (record && !jobLife(record.job).open) return record.steps
  const steps = inOrder({ ...Object.fromEntries((record?.steps || []).map(s => [s.n, s])), ...byNumber })
  const again = steps.findLast(s => s.kind === 'again')?.n || 0
  return steps.map(s => (isRunning(s) && s.n < again ? { ...s, state: 'stopped' } : s))
}

/** The state of a card in a word; a yes only started a job. */
const cardWord = (card) => (startedJob(card) ? 'started' : card?.state || 'waiting')

/** How a step stands; a step that made a card stands as its card does. */
export function stepState(step, actions) {
  const card = step.kind === 'card' && actions?.[step.action_id]
  return card ? CARD[card.state] || 'waiting' : step.state
}
export const stepWord = (t, step, actions) => t(`hud.flow.state.${stepState(step, actions)}`)

export function titleOf(t, step, actions) {
  if (step.kind === 'tool') return toolName(t, step.name)
  if (step.kind === 'card') return t('hud.flow.kind.card', { what: actions?.[step.action_id]?.title || toolName(t, step.name) })
  return t(`hud.flow.kind.${step.kind}`)
}

function noteOf(t, step, { actions, message }) {
  const failed = step.state === 'failed'
  if (step.kind === 'asked') return message
  if (step.kind === 'goal') return step.out?.[0] || ''
  if (step.kind === 'again') return t(`hud.flow.again.${step.code}`)
  if (step.kind === 'given' && step.given) {
    return [t('hud.flow.note.messages', { count: step.given.messages }), t('hud.flow.note.facts', { count: step.given.facts.length }),
      ...(step.given.customers?.length ? [t('hud.flow.note.customers', { count: step.given.customers.length })] : [])].join(', ')
  }
  if (failed && step.code) return t(`hud.flow.code.${step.code}`, { defaultValue: t('hud.flow.code.other') })
  if (step.kind === 'card') {
    const fields = actions?.[step.action_id]?.fields || []
    return (['to', 'task', 'title', 'name', 'fact'].map(k => fields.find(f => f.key === k)).find(Boolean) || fields[0] || step.in?.[0])?.value || ''
  }
  if (step.kind === 'think') return step.model ? modelName(step.model) : ''
  if (step.kind === 'tool' && step.state !== 'running') return failed ? t('hud.flow.state.failed') : outOf(t, step)[0] || ''
  if (step.kind === 'tool') return step.in?.find(x => !['true', 'false'].includes(x.value) && x.key !== 'limit')?.value || ''
  if (step.kind === 'said') return step.out?.[0] || ''
  return ''
}

/** What came out, in lines. A tool that found nothing says so. */
export function outOf(t, step) {
  const lines = [...(step.out || [])]
  if (Number.isInteger(step.found)) lines.unshift(t(`hud.flow.found.${step.name === 'web_search' ? 'results' : 'mails'}`, { count: step.found }))
  if (step.more) lines.push(t('hud.flow.more', { count: step.more }))
  if (!lines.length && step.kind === 'tool' && step.state === 'done' && !step.gone && !step.from?.length) lines.push(t(step.name === 'ask_choices' ? 'hud.flow.asked' : 'hud.flow.nothing'))
  return lines
}

/** The rows of the chart: tools and cards of one round that ran side by side stand side by side. */
export function rowsOf(t, steps, about) {
  const rows = []
  for (const step of steps) {
    const state = stepState(step, about.actions)
    // a card's place for the time says how it stands: that is what the person waits for
    const time = step.state === 'running' || ['asked', 'goal', 'again'].includes(step.kind) ? null
      : step.kind === 'card' ? t(`hud.flow.cardShort.${cardWord(about.actions?.[step.action_id])}`) : seconds(t, step.ms)
    const title = titleOf(t, step, about.actions)
    const note = noteOf(t, step, about)
    // the message, a model's name and what a card is about are data; the rest are Kalmex's own words
    const of = step.kind === 'asked' ? 'person' : ['think', 'card', 'goal', 'said'].includes(step.kind) && step.state !== 'failed' ? 'business' : null
    const node = { key: String(step.n), step, state, icon: ICONS[step.name] || ICONS[step.kind] || 'dots', title, note, of, time,
      name: [title, note, stepWord(t, step, about.actions), time].filter(Boolean).join(', ') }
    const last = rows.at(-1)
    // `turn`: a job runs its tools one after the other
    const beside = ['tool', 'card'].includes(step.kind) && !step.turn && last?.round === step.round && last.tools
    if (beside) last.nodes.push(node)
    else rows.push({ key: node.key, round: step.round, tools: ['tool', 'card'].includes(step.kind), nodes: [node] })
  }
  return rows.map(r => ({ ...r, label: t('hud.flow.beside', { count: r.nodes.length }) }))
}

/** One opened step as parts: [{ key, title, lines?, pairs?, links?, text?, mark? }], in the order they are read. */
export function partsOf(t, step, steps, { actions, record, message }) {
  const parts = []
  const add = (key, more) => parts.push({ key, title: t(`hud.flow.part.${key}`), ...more })
  const tool = ['tool', 'card'].includes(step.kind)
  add('did', { lines: [t(`hud.flow.did.${step.kind === 'think' && step.state === 'failed' ? 'refused' : step.kind}`, { tool: toolName(t, step.name), model: step.model ? modelName(step.model) : '' })] })
  if (step.gone) add('gone', { lines: [t('hud.flow.gone')] })
  // the AI's own words before the step are the only reason there is; without them the lines below say so, further down
  const before = tool ? steps.find(s => s.kind === 'said' && s.round === step.round) : null
  if (before) add('why', { quote: before.out || [], lines: [t('hud.flow.why.before')] })
  if (step.kind === 'asked') add('out', { lines: [message] })
  if (step.kind === 'goal') add('goal', { lines: step.out })
  if (step.kind === 'again') add('why', { lines: [t(`hud.flow.again.${step.code}`)] })
  if (step.kind === 'given' && step.given) {
    const g = step.given
    add('chat', { lines: [t('hud.flow.given.messages', { count: g.messages }), ...(g.summary ? [t('hud.flow.given.summary')] : []),
      ...(g.files.length ? [t('hud.flow.given.files', { names: g.files.join(', ') })] : [])] })
    add('facts', { lines: g.facts.length ? g.facts : [t('hud.flow.given.noFacts')] })
    if (g.customers) add('customers', { lines: g.customers.length ? g.customers : [t('hud.flow.given.noCustomers')] })       // an answer from before did not write them down
    add('business', { pairs: g.business.map(x => [keyName(t, x.key), x.value]) })
    add('now', { lines: [g.now] })
    add('tools', { lines: [g.tools.map(x => toolName(t, x)).join(', ')] })
    if (record?.instruction) add('instruction', { text: record.instruction.text, lines: record.instruction.same ? [] : [t('hud.flow.given.changed')] })
  }
  if (step.kind === 'think') {
    const read = steps.filter(s => s.n < step.n && ['tool', 'card'].includes(s.kind)).length
    add('in', { lines: [t('hud.flow.think.in'), ...(read ? [t('hud.flow.think.results', { count: read })] : [])] })
    const next = steps.filter(s => s.n > step.n && s.round === step.round && s.kind !== 'said').map(s => titleOf(t, s, actions))
    if (next.length) add('out', { lines: [t('hud.flow.think.next', { what: next.join(', ') })] })
  }
  if (tool) {
    if (step.in?.length) add('in', { pairs: step.in.map(x => [keyName(t, x.key), x.value === 'true' ? t('hud.flow.yes') : x.value]) })
    const card = actions?.[step.action_id]
    const out = step.kind === 'card' ? [t(`hud.flow.card.${cardWord(card)}`), card?.result?.text].filter(Boolean) : outOf(t, step)
    if (out.length) add('out', { lines: out })
    if (step.from?.length) add('from', { links: step.from.map(x => ({ ...x, kindWord: t(`hud.flow.from.${x.kind}`) })) })
  }
  if (step.kind === 'said') add('out', { lines: step.out || [] })
  if (step.state === 'failed' && step.code) add('problem', { lines: [t(`hud.flow.code.${step.code}`, { defaultValue: t('hud.flow.code.other') })] })
  if (step.kind === 'answer' && record?.job?.result) add('result', { words: record.job.result })
  if (['answer', 'own'].includes(step.kind) && record?.words) {
    const w = record.words
    add('changed', { mark: w.state, lines: [t(`hud.flow.words.${w.state}`, { count: w.chars, wrote: w.wrote }),
      ...(w.state === 'same' && w.parts > 1 ? [t('hud.flow.words.parts', { count: w.parts })] : [])] })
  }
  if (!before && step.kind !== 'again') add('why', { lines: [t(`hud.flow.why.${tool ? 'none' : step.state === 'stopped' ? 'stopped' : ['asked', 'goal', 'given', 'own'].includes(step.kind) ? 'code' : step.kind}`)] })
  if (step.state !== 'running' && !['asked', 'goal', 'again'].includes(step.kind)) {
    add('time', { lines: [[seconds(t, step.ms), step.cost_usd != null ? money(t, step.cost_usd) : null].filter(Boolean).join(', ')] })
  }
  return parts
}

/** Everything about one answer as text: for the person's own notes, or to send to who looks after this Kalmex. */
export function textOf(t, { message, answer, steps, record, actions }) {
  const out = record?.job ? [t('hud.flow.job.title'), '', record.job.title, ''] : [t('hud.flow.title'), '', `${t('hud.flow.kind.asked')}: ${message}`, '']
  for (const step of steps) {
    out.push(`${step.n}. ${titleOf(t, step, actions)} (${stepWord(t, step, actions)})`)
    for (const p of partsOf(t, step, steps, { actions, record, message })) {
      const lines = [...(p.quote || []).map(q => `"${q}"`), ...(p.lines || []), ...(p.pairs || []).map(([k, v]) => `${k}: ${v}`),
        ...(p.links || []).map(x => [x.kindWord, x.label, x.url].filter(Boolean).join(': ')), ...(p.text ? [p.text] : []), ...(p.words ? [p.words] : [])]
      out.push(`   ${p.title}: ${lines.join('\n      ')}`)
    }
    for (const r of record?.remarks || []) if (r.step === step.n) out.push(`   ${t('hud.flow.wrong.said')}: ${r.text}`)
    out.push('')
  }
  if (answer) out.push(`${t('hud.flow.kind.answer')}:`, answer, '')
  if (record) out.push(t('hud.flow.total', { time: seconds(t, record.ms), cost: costOf(t, record) }))
  return out.join('\n')
}
