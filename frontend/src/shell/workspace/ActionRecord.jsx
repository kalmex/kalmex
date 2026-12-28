// What Kalmex did, line by line: the one part the Action log window and the chat draw it with. A line is one action, or
// several of the same kind and end on one day as one line with their count; each opens. An open action says when it was,
// which message it came from (a link to that place in the chat), what became of the thing since, and has the buttons the
// server says this person may press now (`can`, backend/services/registry/action_doors.py): nothing is worked out here.
// A press goes through the act's own route and its own question; then the row is read again, so it always shows what the
// record holds, also when somebody else was faster.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Bar, Button, IconButton, Chip, Cluster, Data, Dialog, DocumentLink, Hint, Menu, MenuFold, Stack, Text, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { actionText, outcomeWord } from '../../hud/chat2/actionText.js'
import { gmailLink } from '../../hud/chat2/actionOutcome.js'
import { ResultView } from '../../hud/chat2/rows/OpenRows.jsx'
import { FoundSoFar } from '../../hud/chat2/SearchProof.jsx'
import { createWorkClient } from '../../hud/work/workClient.js'
import { chatHref } from '../../lib/chatOutcome.js'
import { includesPhrase } from '../../lib/factText.js'
import { formatDateTime, formatMoneyByKind } from '../../lib/format.js'
import { refusalOf } from '../backend/refusal.js'
import { Refusal } from '../ui/refusal.jsx'
import { usePlaces, usePlaceState } from '../places/Places.jsx'
import { createActionLogClient } from './actionLogClient.js'
import { createFactsClient } from './factsClient.js'
import { CorrectDialog, ForgetDialog } from './FactDialogs.jsx'
import { FactReview } from './FactReview.jsx'

const AT_ONCE = 30            // rows of a line read when it opens, and with each "Show more"
const SAVED = ['kept', 'rule', 'confirmed', 'restored']
const ICONS = { update_task: 'tasks', kept: 'brain', rule: 'brain', confirmed: 'brain', restored: 'brain', undone: 'undo', forgotten: 'trash', erased: 'trash', refused: 'close',
  create_task: 'tasks', save_customer: 'person', add_calendar_block: 'clock', move_calendar_block: 'clock', remove_calendar_block: 'clock', send: 'mail', draft: 'mail', delete: 'trash', work: 'clock', approval: 'chat',
  several: 'dots', blind: 'lock' }
const post = body => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export const lineKey = line => line.fold ? [line.day, line.fold, line.state, line.needs_you].join(':') : line.key || line.id

const kindWord = (t, row) => t(`ws.actions.kind.${row.what}`, { defaultValue: '' })
const iconOf = kind => ICONS[kind] || 'save'
const nameOf = (t, row) => !row.readable ? t('ws.actions.blind') : row.title || kindWord(t, row) || t('ws.actions.untitled')

/** What became of the thing since: a word for the row's end, or null when it stands as it was done. */
function sinceOf(row) {
  const { fact, task } = row
  if (row.undone) return 'undone'
  if (fact && SAVED.includes(row.kind) && ['changed', 'undone', 'forgotten'].includes(fact.state)) return fact.state
  if (fact && row.kind === 'forgotten' && fact.state === 'saved') return 'restored'
  if (task && !task.status) return 'removed'
  return null
}

function End({ row, t }) {
  const since = sinceOf(row)
  const word = since ? t(`ws.actions.since.${since}`) : outcomeWord(t, row)
  const state = actionText(row.state, null, row).chip
  return row.needs_you || state === 'failed' || row.group === 'not_confirmed'
    ? <Chip state={state}>{word}</Chip> : <span data-testid="action-outcome">{word}</span>
}

function costText(t, row) {
  if (row.cost_usd != null) return t('ws.actions.cost', { amount: formatMoneyByKind('cost', row.cost_usd, 'USD') })
  return row.open ? t('ws.actions.costOpen') : ''
}

/** The message a row came from: a link to that place in its chat. Its first words stand on it, unless the message held
 *  a fact that was forgotten since. */
function FromMessage({ message, factTitle, onOpenChat, t }) {
  if (!message) return null
  const showWords = message.words && !(factTitle && includesPhrase(factTitle, message.words))
  const open = event => {
    if (!onOpenChat || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    onOpenChat(message.chat, message.request)
  }
  return <Hint data-wrap data-testid="action-message">{t('ws.actions.from')}{' '}
    <DocumentLink href={chatHref(message.chat, message.request)} onClick={open} data-testid="action-open-chat">
      {showWords ? <Data of="person">{message.words}</Data> : t('ws.actions.openMessage')}
    </DocumentLink>
  </Hint>
}

function FactNow({ fact, kind, t }) {
  return <>
    {fact.old ? <Hint data-wrap>{t('ws.actions.fact.old')} <Data of="business">{fact.old}</Data></Hint> : null}
    {fact.now ? <Hint data-wrap>{t('ws.actions.fact.now')} <Data of="business">{fact.now}</Data></Hint> : null}
    {fact.state === 'gone' && kind !== 'erased' ? <Hint data-wrap>{t('ws.actions.fact.gone')}</Hint> : null}
    {fact.state === 'waits' ? <Hint data-wrap>{t('hud.chat2.facts.waits')}</Hint> : null}
  </>
}

/** The buttons of one action. `after`: read the row again; it says what the record holds now. */
function Acts({ row, backend, onOpenChat, after, t }) {
  const { open, leaveTo } = usePlaces()
  const facts = useMemo(() => createFactsClient({ backend }), [backend])
  const [busy, setBusy] = useState('')
  const [problem, setProblem] = useState(null)
  const [dialog, setDialog] = useState(null)             // { change | forget | review: fact } | { result: id } | { remove: task }
  const [finds, setFinds] = useState(false)
  const pressed = useRef(false)
  const can = row.can || []
  async function run(name, act) {
    if (pressed.current) return
    pressed.current = true
    setBusy(name); setProblem(null)
    try { await act() } catch (error) {
      setProblem(refusalOf(t, error, 'ws.actions.failed'))
      setDialog(null)
      await after()
    } finally { pressed.current = false; setBusy('') }
  }
  const undo = () => run('undo', async () => {
    if (row.undo) {
      await backend.json(`/brain/v2/actions/${encodeURIComponent(row.undo)}/undo`, { method: 'POST' })
      return after()
    }
    const got = await backend.json(`/brain/v2/chats/${encodeURIComponent(row.message.chat)}/requests/${encodeURIComponent(row.message.request)}/facts/${encodeURIComponent(row.fact.id)}/undo`, { method: 'POST' })
    if (!got?.undone && got?.reason !== 'changed') throw new Error()
    await after()
  })
  // the question is asked about the fact as it is now; when it is something else by now, the row says so instead
  const ask = (name, statuses) => run(name, async () => {
    const fact = await facts.one(row.fact.id)
    if (statuses.includes(fact.status)) setDialog({ [name]: fact })
    else await after()
  })
  const task = change => backend.json(`/tasks/${encodeURIComponent(row.task.id)}`, change)
  const finish = () => run('done', async () => { await task({ ...post({ status: 'done' }), method: 'PATCH' }); await after() })
  const remove = () => run('delete', async () => { await task({ ...post({ confirm: true }), method: 'DELETE' }); setDialog(null); await after() })
  const stop = () => run('stop', async () => { await createWorkClient({ backend }).stop(row.work); await after() })
  const retry = () => run('retry', async () => {
    await backend.json(`/brain/v2/chats/${encodeURIComponent(row.message.chat)}/requests`,
      post({ id: row.retry, origin: 'retry', origin_ref: row.message.request }))
    if (onOpenChat) onOpenChat(row.message.chat, row.retry)
    else await after()
  })
  const done = async () => { setDialog(null); await after() }
  const main = new Set(['undo', 'restore', 'card', 'task', 'result', 'retry', 'stop'])
  const press = { undo, change: () => ask('change', ['active']), forget: () => ask('forget', ['active', 'unconfirmed']),
    restore: () => ask('restore', ['forgotten']), stop, retry, done: finish, delete: () => setDialog({ remove: row.task }),
    task: () => open('/tasks?task=' + encodeURIComponent(row.task.id)),
    found: () => setFinds(!finds), result: () => setDialog({ result: row.result }), card: onOpenChat && (() => onOpenChat(row.message.chat, row.message.request)) }
  const buttons = can.filter(name => press[name])
  const primary = buttons.find(name => main.has(name)) || buttons.find(name => name !== 'delete' && name !== 'forget')
  const mail = can.includes('mail') && gmailLink({ kind: 'send', told: row.mail })
  return <>
    {buttons.length || mail || row.tried ? <div data-testid="action-acts"><Bar>
      {buttons.map(name => name === 'delete' ? (
        <IconButton key={name} icon="trash" label={t('ws.actions.can.delete')} data-testid="action-delete"
          disabled={!!busy} onClick={press.delete} />
      ) : name === primary ? <Button key={name} compact variant="secondary" data-testid={`action-${name}`}
        disabled={!!busy} aria-busy={busy === name ? 'true' : undefined} onClick={press[name]}>{t(`ws.actions.can.${name}`)}</Button>
        : <QuietButton key={name} data-testid={`action-${name}`} disabled={!!busy} aria-busy={busy === name ? 'true' : undefined} onClick={press[name]}>{t(`ws.actions.can.${name}`)}</QuietButton>)}
      {mail ? <DocumentLink href={mail} data-testid="action-mail">{t('chat.openGmail')}</DocumentLink> : null}
      {row.tried ? <Button compact variant={primary ? "ghost" : "secondary"} data-testid="action-tried"
        onClick={() => onOpenChat ? onOpenChat(row.message.chat, row.tried) : leaveTo(chatHref(row.message.chat, row.tried))}>{t('ws.actions.tried')}</Button> : null}
    </Bar></div> : null}
    <Refusal value={problem} />
    {finds ? <FoundSoFar backend={backend} chat={row.message.chat} request={row.message.request} /> : null}
    {dialog?.change ? <CorrectDialog fact={dialog.change} client={facts} onDone={done} onClose={done} /> : null}
    {dialog?.forget ? <ForgetDialog fact={dialog.forget} client={facts} onDone={done} onClose={done} /> : null}
    {dialog?.restore ? <FactReview fact={dialog.restore} client={facts} onDone={done} onClose={done} /> : null}
    {dialog?.result ? <ResultView backend={backend} resultId={dialog.result} onClose={() => setDialog(null)} /> : null}
    {dialog?.remove ? <Dialog id="task-delete" title={t('ws.tasks.confirm')} onClose={() => setDialog(null)}>
      <Stack>
        <Text><Data of="model">{row.title}</Data></Text>
        <WindowFoot plain away={<QuietButton disabled={!!busy} onClick={() => setDialog(null)}>{t('ws.tasks.cancel')}</QuietButton>}>
          <Button variant="main" disabled={!!busy} onClick={remove}>{t('ws.tasks.delete')}</Button>
        </WindowFoot>
      </Stack>
    </Dialog> : null}
  </>
}

function One({ action, message, ...rest }) {
  const { t } = rest
  return <Stack data-action={action.id}>
    <Cluster><span>{action.title ? <Data of="model">{action.title}</Data> : nameOf(t, action)}</span><End row={action} t={t} /></Cluster>
    <About row={action} t={t} />
    <Acts row={{ ...action, message }} {...rest} />
  </Stack>
}

function About({ row, t }) {
  const { by } = actionText(row.state, null, row)
  return <>
    {row.fact ? <FactNow fact={row.fact} kind={row.kind} t={t} /> : null}
    {by ? <Hint data-wrap data-testid="action-by">{t(`ws.actions.by.${by}`)}</Hint> : null}
  </>
}

function Record({ line: given, backend, onOpenChat }) {
  const { t } = useTranslation()
  const client = useMemo(() => createActionLogClient({ backend }), [backend])
  const [read, setRead] = useState(null)                 // { of, row }: the row read again after a press on `given`
  const [open, setOpen] = usePlaceState('open:' + (lineKey(given) || given.at), false)
  const row = (read?.of === given && read.row) || given
  const lost = read?.of === given && !read.row
  const after = useCallback(async () => {
    if (!given.key) return
    try {
      const page = await client.rows([given.key], { fold: false })
      setRead({ of: given, row: page.rows[0] || null })
    } catch { /* the row stays as it was read; the next change of the list reads it again */ }
  }, [client, given])
  const kind = row.readable ? kindWord(t, row) : ''
  const cost = costText(t, row)
  const name = nameOf(t, row)
  return (
    <MenuFold id={`action-${lineKey(given) || given.at}`} icon={iconOf(row.readable ? row.what : 'blind')} title={name} note={<End row={row} t={t} />} open={open} onToggle={setOpen}
      data-wrap-name="" data-action={row.id || ''} data-group={row.group} data-state={row.state} data-fact={row.fact?.state}>
      {open ? <Stack>
        <Hint data-testid="action-when">{kind && kind !== name ? `${kind} · ` : ''}<Data of="business">{formatDateTime(row.at)}</Data></Hint>
        {lost ? <Hint data-wrap>{t('ws.actions.lost')}</Hint> : <>
          <FromMessage message={row.message} factTitle={row.fact && name} onOpenChat={onOpenChat} t={t} />
          {!row.actions ? <About row={row} t={t} /> : null}
          {cost ? <Hint data-testid="action-cost">{cost}</Hint> : null}
          {row.actions?.map((action, index) => <One key={action.id || index} action={action} message={row.message}
            backend={backend} onOpenChat={onOpenChat} after={after} t={t} />)}
          {row.readable ? <Acts row={row} backend={backend} onOpenChat={onOpenChat} after={after} t={t} /> : null}
        </>}
      </Stack> : null}
    </MenuFold>
  )
}

function Folded({ line, backend, onOpenChat }) {
  const { t } = useTranslation()
  const client = useMemo(() => createActionLogClient({ backend }), [backend])
  const [open, setOpen] = usePlaceState('open:' + lineKey(line), false)
  const [asked, setAsked] = useState(AT_ONCE)
  const [got, setGot] = useState(null)                   // the rows as they are now, by the keys that were read
  const [problem, setProblem] = useState(null)
  const own = line.rows
  const keys = own ? '' : line.keys.slice(0, asked).join()
  useEffect(() => {
    if (!open || own) return undefined
    let active = true
    setProblem(null)
    client.rows(keys.split(','), { fold: false }).then(rows => { if (active) setGot(rows.rows) },
      error => { if (active) setProblem(error || new Error()) })
    return () => { active = false }
  }, [open, own, keys, client])
  const title = t(`ws.actions.fold.${line.fold}`, { count: line.count, defaultValue: t('ws.actions.fold.other', { count: line.count }) })
  const rows = own ? own.slice(0, asked) : got
  return (
    <MenuFold id={`actions-${lineKey(line)}`} icon={iconOf(line.fold)} title={title} open={open} onToggle={setOpen} data-wrap-name="" data-fold={line.fold} data-count={line.count}
      data-group={line.group} data-state={line.state}
      note={<End row={line} t={t} />}>
      {open ? <>
        {!rows && !problem ? <Hint>{t('ws.actions.loading')}</Hint> : null}
        <Refusal value={problem && refusalOf(t, problem, 'ws.ops.loadFailed')} />
        {rows ? <Menu label={title}>{rows.map((row, i) => <Record key={row.key || `blind-${i}`} line={row} backend={backend} onOpenChat={onOpenChat} />)}</Menu> : null}
        {line.count > asked && rows ? <Cluster><Button compact variant="ghost" onClick={() => setAsked(asked + AT_ONCE)}>{t('ws.actions.more')}</Button></Cluster> : null}
      </> : null}
    </MenuFold>
  )
}

/** Lines as GET /background/actions gives them. onOpenChat(chat, request): this screen's own way to a place in a chat. */
export function ActionRecord({ lines, backend, onOpenChat, label }) {
  const draw = (line, i) => {
    const Line = line.fold ? Folded : Record
    return <Line key={lineKey(line) || `blind-${i}`} line={line} backend={backend} onOpenChat={onOpenChat} />
  }
  return <Menu label={label} data-testid="action-record">{lines.map(draw)}</Menu>
}
