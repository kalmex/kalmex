import { useContext, useState } from 'react'
import { useActionPosts } from '../useActionPosts.js'
import { useDraftNow } from '../useDraftNow.js'
import { Button, Choice, Cluster, Data, Field, Hint, Icon, Stack, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { DocumentLink } from '../../../lib/kit.js'
import { RequestContext } from '../RequestContext.js'
import { isLiveJob } from '../Running.jsx'
import { FlowWindow } from '../../flow/FlowPlaces.jsx'
import { jobLife, startedJob } from '../requestState.js'

function words(value) {
  return typeof value === 'string' ? value : JSON.stringify(value)
}

/** How an action stands, in one word. A job's card says how the job stands, for its yes only started it: those words are
 *  the job's own, from the one table of a work's state. */
const standing = (action) => (action.replaced ? 'replaced' : action.state !== 'done' ? action.state : action.undone ? 'undone' : action.by_itself ? 'byItself' : 'done')
function jobOf(action) {
  return action.state === 'done' && action.job ? jobLife(action.job).job : null
}

function standingWord(t, action) {
  const job = jobOf(action)
  if (job) return t(job.card)
  return t(`hud.chat2.many.${standing(action)}`)
}

export function shortState(t, action, became = null) {
  if (became) return t(`hud.chat2.requests.${became}InGmail`)
  const how = standing(action)
  if (how === 'waiting') return t('hud.chat2.requests.waiting')
  if (how !== 'done' || action.job) return standingWord(t, action)
  if (action.tool === 'send_draft') return t('hud.chat2.requests.sent')
  if (action.tool === 'save_draft') return t('hud.chat2.requests.saved')
  if (action.tool === 'create_task') return t('hud.chat2.requests.added')
  return t('hud.chat2.requests.approved')
}

function summary(actions, t, became) {
  if (actions.length === 1) {
    const how = shortState(t, actions[0], became)
    return t('hud.chat2.many.total', { count: actions.length, details: how[0].toLowerCase() + how.slice(1) })
  }
  const parts = []
  const jobs = actions.map(jobOf).filter(Boolean).sort((a, b) => a.place - b.place)
  const own = actions.filter(a => !jobOf(a)).map(standing)
  const add = (states) => {
    for (const state of states) {
      const count = own.filter(x => x === state).length
      if (count) parts.push(t(state === 'waiting' ? 'hud.chat2.requests.wait' : state === 'byItself' ? 'hud.chat2.requests.automatic' : `hud.chat2.many.count.${state}`, { count }))
    }
  }
  add(['done', 'byItself', 'undone'])
  for (const key of [...new Set(jobs.map(job => job.count))]) {
    parts.push(t(key, { count: jobs.filter(job => job.count === key).length }))
  }
  add(['waiting', 'failed', 'rejected', 'replaced', 'unsure'])
  return t('hud.chat2.many.total', { count: actions.length, details: parts.join(', ') })
}

/** Words with a mail address in them: a line too short for the address breaks after its @, and nowhere else while what
 *  follows has room on a line of its own. */
export function Address({ children }) {
  return String(children).split(/(?<=@)(\S+)/).map((part, i) => (i % 2 ? <span key={i} className="cb-host">{part}</span> : part))
}

/** One detail of a card: its name and its value; a list as a list, a long text folded to its first lines. */
export function Detail({ field: { label, value, items, long }, t }) {
  const [open, setOpen] = useState(false)
  const text = words(value)
  const folds = long && text.length > 160
  const name = <Hint data-wrap><Data of="business">{label}</Data></Hint>
  if (items?.length > 1) {
    return <Stack>{name}<ol style={{ margin: 0, paddingInlineStart: 20, display: 'grid', gap: 4, overflowWrap: 'anywhere' }}>
      {items.map((x, i) => <li key={i}><Data of="business">{x}</Data></li>)}</ol></Stack>
  }
  return <Cluster>
    {name}
    <Data of="business" block style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{folds && !open ? text.slice(0, 140).trimEnd() + '...' : text}</Data>
    {folds ? <Button compact variant="ghost" aria-expanded={open ? 'true' : 'false'} onClick={() => setOpen(o => !o)}>
      {t(open ? 'hud.chat2.many.less' : 'hud.chat2.many.more')}</Button> : null}
  </Cluster>
}

/** A part of a waiting card the person may change: one of its choices, or (`free`) words of their own. */
export function Part({ field: { label, value, choices, free }, change, disabled, onEdit, t }) {
  const [own, setText] = useState(null)
  const setOwn = next => { setText(next); onEdit(next !== null) }        // no yes while words stand here that the card does not have
  const listed = choices?.length ? (choices.includes(value) ? choices : [value, ...choices]) : null
  const name = <Hint data-wrap><Data of="business">{label}</Data></Hint>
  const keep = () => { if (own.trim() !== value) change(own.trim()); setOwn(null) }
  if (own !== null) {
    return <Stack>
      <Field label={label} value={own} maxLength={200} autoFocus onChange={e => setText(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && own.trim()) { e.preventDefault(); keep() } }} />
      <WindowFoot plain away={<QuietButton onClick={() => setOwn(null)}>{t('hud.chat2.many.cancel')}</QuietButton>}>
        <Button variant="main" compact disabled={!own.trim()} onClick={keep}>{t('hud.chat2.many.apply')}</Button>
      </WindowFoot>
    </Stack>
  }
  const mine = free ? <Button variant="link" disabled={disabled} aria-label={t('hud.chat2.many.own') + ': ' + label}
    onClick={() => setOwn(words(value))}>{t('hud.chat2.many.own')}</Button> : null
  return !listed ? <Cluster>{name}<Data of="business" block style={{ overflowWrap: 'anywhere' }}>{words(value)}</Data>{mine}</Cluster> : <Stack>
    {name}
    <Choice label={label + ': ' + words(value)} value={value} empty={words(value)} disabled={disabled}
      options={listed.map(v => ({ value: v, label: v, data: 'business' }))}
      data-wrap-value="" searchLabel={t('hud.work.needs.search')} noMatch={t('ws.settings.noMatch')} onChange={change} />
    {mine ? <Cluster>{mine}</Cluster> : null}
  </Stack>
}

/** What an action is about, in the words of its card. */
export const aboutOf = (action) => action.fields.find(f => ['title', 'task', 'fact', 'facts', 'subject', 'name'].includes(f.key))?.value

/** Opens the very thing an action left behind, in a tab of its own. */
export function OpenLink({ link, title, t }) {
  return /^https?:\/\//i.test(link || '')
    ? <DocumentLink href={link} aria-label={t('hud.chat2.many.open') + ': ' + title}>{t('hud.chat2.many.open')}</DocumentLink> : null
}

export function Mark({ look }) {
  return <span className="cb-line__mark" data-k-inner="mark" data-state={look} aria-hidden="true">
    {look === 'done' || look === 'byItself' ? <Icon name="check" /> : look === 'waiting' ? null : <Icon name="close" />}
  </span>
}

function Card({ action, mine, backend, rt, t, onOpen }) {
  const { state, result, action_id: id } = action
  const { post, pending, error } = useActionPosts([action], mine, backend)
  const { show, read } = useContext(RequestContext)
  const [open, setOpen] = useState(false)
  const [steps, setSteps] = useState(false)
  const became = useDraftNow(action, mine, backend)
  const title = words(aboutOf(action) || action.title)
  const waiting = mine && state === 'waiting'
  const job = mine && startedJob(action) && jobLife(action.job)
  const mail = action.draft && (state === 'done' || state === 'unsure') && action.fields.some(f => f.key === 'text')
  const explain = state === 'unsure' || state === 'failed'
  const expanded = open || explain
  return <li data-record={id} data-state={state}>
    <div className="cb-entry">
      <Mark look={became === 'gone' ? 'undone' : standing(action)} />
      <Button variant="link" data-cb-name="" data-testid="chat2-details"
        aria-expanded={expanded} disabled={explain} title={action.title}
        onClick={() => setOpen(o => !o)}>
        <Data of="business">{title}</Data><i>{shortState(t, action, became)}</i>
      </Button>
      {waiting && <Button variant="link" onClick={() => show([id])}>{t('hud.chat2.many.open')}</Button>}
      {mine && action.undo && <Button variant="link" disabled={pending(action)} data-testid="chat2-undo"
        aria-label={t('deck.undo') + ': ' + title} onClick={() => post(action, 'undo', {})}>{t('deck.undo')}</Button>}
      {result?.task_id && !action.undone && <Button variant="link" onClick={() => onOpen({ taskId: result.task_id })}>{t('hud.chat2.many.open')}</Button>}
      {!became && <OpenLink link={result?.link} title={action.title} t={t} />}
      {mine && mail && <Button variant="link" onClick={() => read({ id, record: true })}>{t('hud.chat2.requests.read')}</Button>}
      {job && <>
        {job.cut && <Button variant="link" disabled={pending(action)} data-testid="chat2-job-go-on"
          onClick={() => post(action, 'job', { do: 'go_on' })}>{t('hud.chat2.job.goOn')}</Button>}
        <Button variant="link" data-testid="chat2-job-flow" onClick={() => setSteps(true)}>{t('hud.flow.job.open')}</Button>
        {steps && <FlowWindow rt={rt} card={id} backend={backend} onClose={() => setSteps(false)} />}
      </>}
    </div>
    {expanded && <Stack>
      <Data of="business">{action.title}</Data>
      {action.fields.map(f => <Detail key={f.key} field={f} t={t} />)}
      {action.outside.map((source, i) => <Hint key={i} data-wrap>{t('hud.chat2.many.page', { source })}</Hint>)}
      {result?.text ? <Data of="business" block data-testid="chat2-happened">{result.text}</Data>
        : state === 'unsure' && <Hint data-wrap>{t('hud.chat2.many.check')}</Hint>}
      {mine && state === 'failed' && <Button compact disabled={pending(action)}
        onClick={() => post(action, 'decide', { decision: 'approve' })}>{t('hud.chat2.many.retry')}</Button>}
    </Stack>}
    {error(action) && <Hint role="alert" data-wrap>{t(action.undo ? 'hud.chat2.many.undoFailed' : 'hud.chat2.many.error')}</Hint>}
  </li>
}

/** The exchange keeps the record, including actions which no longer have a waiting card. */
export function ActionCards({ actions = [], mine, backend, t, rt, onOpen }) {
  const { show } = useContext(RequestContext)
  const [open, setOpen] = useState(false)
  const became = useDraftNow(actions.length === 1 ? actions[0] : null, mine, backend)
  if (!actions.length || (mine && actions.length === 1 && isLiveJob(actions[0]))) return null
  const waiting = actions.filter(action => action.state === 'waiting')
  const mark = actions.find(action => action.state === 'unsure' || action.state === 'failed') || waiting[0] || actions[0]
  return <div className="cb cb-line">
    <Button variant="link" data-testid="chat2-count"
      data-records={JSON.stringify(actions.map(a => a.action_id))} aria-expanded={open}
      onClick={() => {
        setOpen(!open)
        if (!open && mine && waiting.length) show(waiting.map(a => a.action_id), true)
      }}>
      <Mark look={became === 'gone' ? 'undone' : standing(mark)} /><span>{summary(actions, t, became)}</span><span className="cb-turn"><Icon name="down" /></span>
    </Button>
    {open && <ul>{actions.map(action => <Card key={action.action_id} action={action} mine={mine} t={t} rt={rt} backend={backend} onOpen={onOpen} />)}</ul>}
  </div>
}
