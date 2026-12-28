import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, Button, Chip, Cluster, Hint, Menu, MenuFold, SectionHead, Stack, Table, TableRow } from '@kalmex/ui/react'
import { ResultView } from '../chat2/rows/OpenRows.jsx'
import { FoundSoFar } from '../chat2/SearchProof.jsx'
import { useWorkspace } from '../../shell/workspace/WorkspaceProvider.jsx'
import { useLive } from '../../live/useLive.js'
import { useWorkRecord } from './workRecord.js'
import { refusalOf } from '../../shell/backend/refusal.js'
import { Refusal } from '../../shell/ui/refusal.jsx'
import { formatMoneyByKind, formatDateTime } from '../../lib/format.js'
import { CheckProgress } from '../../shell/workspace/CheckProgress.jsx'
import { noticeWords } from '../../shell/workspace/checkLine.js'


function costText(t, row, open) {
  if (row.cost_usd == null) return row.open ? t('hud.work.notSettled') : ''
  const value = formatMoneyByKind('cost', row.cost_usd, 'USD')
  const amount = row.basis === 'estimated' ? `${value} (${t('ws.use.estimated')})` : value
  const key = open ? 'hud.work.costSoFar' : 'hud.work.cost'
  const text = row.open ? `${t(key, { amount })} ${t('hud.work.partOpen')}` : t(key, { amount })
  // a finished work shows the amount that was approved beside what it really cost: the record's own figure
  // (budget_usd, the approval it ran under), never computed here
  if (open || row.budget_usd == null) return text
  return `${text} ${t('hud.work.ofApproved', { approved: formatMoneyByKind('approval', row.budget_usd, 'USD') })}`
}

import { actionText, outcomeWord } from '../chat2/actionText.js'

function Row({ row, busy, onStop, onOpenChat, fold }) {
  const { t } = useTranslation()
  const { backend } = useWorkspace()
  const life = row.stateWord
  const line = actionText(row.state, null, { ...row, control: life.control })
  // the title is the model's words and the time the record's: data, marked as such (never a line of the words files)
  const name = row.readable ? (row.title ? <Data of="model">{row.title}</Data>
    : t('hud.work.untitled'))
    : t('hud.work.blind')
  const at = row.step_now || Math.min((row.steps_done || 0) + (life.open ? 1 : 0), row.steps_total || 0)
  const step = row.readable && row.steps_total ? t('hud.work.step', { n: at, total: row.steps_total }) : ''
  const cost = row.readable ? costText(t, row, life.open) : ''
  const stopKey = `stop:${row.work_item_id}`
  const stop = row.job && line.stop && life.stoppable && onStop
    ? <Button variant="ghost" compact disabled={busy === stopKey} aria-busy={busy === stopKey ? 'true' : undefined}
      data-testid="work-stop" onClick={() => onStop(row)}>{t('hud.work.stop')}</Button> : null
  const chat = line.chatLink && onOpenChat ? <Button variant="ghost" compact data-testid="work-open-chat"
    onClick={() => onOpenChat(row.chat, row.request)}>{t('hud.work.openChat')}</Button> : null
  const [reading, setReading] = useState(false)
  const [finds, setFinds] = useState(false)
  const found = row.readable && !row.job && row.request && life.cut ? <Button variant="ghost" compact data-testid="work-found"
    aria-expanded={finds} onClick={() => setFinds(!finds)}>{t('ws.actions.can.found')}</Button> : null
  const saved = row.result ? <Button variant="ghost" compact data-testid="work-open-result" onClick={() => setReading(true)}>{t('ws.actions.can.result')}</Button> : null
  // the row's actions sit under its words, so a narrow window keeps the words whole
  const inlineStop = !fold && stop
  const actions = saved || found || chat || inlineStop ? <Cluster>{saved}{found}{chat}{inlineStop}</Cluster> : null
  const result = row.readable && row.action_result
  const details = <>
    {result?.actions?.map((item, i) => <Hint key={i} data-wrap>
      {item.readable && <Data of="model">{item.title}</Data>} {outcomeWord(t, item)}
    </Hint>)}
    {row.readable && !result?.actions && row.mail_results?.map((line, index) => (
      <Hint key={index} data-wrap><Data of="business">{line}</Data></Hint>
    ))}
    {row.answer ? <Hint data-wrap data-testid="work-answer"><Data of="model">{row.answer}</Data></Hint> : null}
    {step ? <Hint>{step}</Hint> : null}
    {cost ? <Hint data-testid="work-cost">{cost}</Hint> : null}
    {line.failure ? <Hint>{t(`work.failure.${line.failure}`)}</Hint> : null}
    <Hint><Data of="business">{formatDateTime(row.created)}</Data></Hint>
  </>
  const tone = result ? actionText(result.state, null, result).chip : life.chip
  const word = result ? outcomeWord(t, result) : life.word ? t(row.mail_results && life.mailWord ? life.mailWord : life.word) : ''
  const state = fold && (tone === 'done' || tone === 'info')
    ? <Hint key="state" data-testid="work-state">{word}</Hint>
    : <Chip key="state" state={tone} data-testid="work-state">{word}</Chip>
  const summary = <Stack key="summary" data-wrap="true">
    {fold ? details : <><span>{name}</span>{details}</>}
    {actions}
    {finds ? <FoundSoFar backend={backend} chat={row.chat} request={row.request} /> : null}
    {reading ? <ResultView backend={backend} resultId={row.result} onClose={() => setReading(false)} /> : null}
  </Stack>
  return (
    <TableRow data-work={row.work_item_id || ''} data-state={row.state} data-stopping={life.stopping ? 'true' : undefined}>
      {fold ? (row.readable ? <Menu data-wrap="true" label={t('ws.biz.background')}>
        <MenuFold id={`work-${row.work_item_id}`} title={name} label={row.title || t('hud.work.untitled')}
          icon="clock" data-wrap-name="" note={state} action={stop}>{summary}</MenuFold>
      </Menu> : <Cluster>{name}{state}</Cluster>) : [summary, state]}
    </TableRow>
  )
}

function Rows({ rows, label, fold, ...rest }) {
  return (
    <Table cols={fold ? "minmax(0, 1fr)" : "minmax(0, 1fr) auto"} label={label} stack>
      {rows.map((row, i) => <Row key={row.work_item_id || `blind-${i}`} row={row} fold={fold} {...rest} />)}
    </Table>
  )
}

function useWorkActions(work, t) {
  const [refused, setRefused] = useState(null)
  const [busy, setBusy] = useState('')
  const stopped = useRef(new Set())        // one stop request per work item here, however fast the clicks come
  useLive(['costs.charges'], work.reread)       // what a row costs; that a job changed is the record's own note
  async function stop(row) {
    const wid = row.work_item_id
    if (!wid || stopped.current.has(wid)) return
    stopped.current.add(wid)
    setBusy(`stop:${wid}`); setRefused(null)
    try {
      await work.stop(wid, row.job)
    } catch (e) {
      stopped.current.delete(wid)
      setRefused(refusalOf(t, e, 'hud.work.stopFailed'))
    } finally {
      setBusy('')
      work.reread()                         // the row's word comes from the record, never from this click
    }
  }
  return { refused, busy, stop }
}

// The old states of work are shown with one way out: the person presses Try again and the record is read again (the one
// retry of a read lives in the shell's client; this screen never polls).
function NotUpdated({ work, t }) {
  return <Cluster>
    <Hint role="status">{t('hud.work.notUpdated')}</Hint>
    <Button variant="ghost" compact data-testid="work-try-again" onClick={() => work.reread()}>{t('history.tryAgain')}</Button>
  </Cluster>
}

// The check of the person's model (S10.33 E8) is background work too, though it is not a work item of a chat: its row stands
// on top of the list while it runs (bar, count, time left) and, once over, says how it ended with the button that opens the
// result in the AI models window. The data is the server's `check` piece of GET /ai/state, read by the screen that opens this.
function CheckRow({ check, onOpenCheck }) {
  const { t } = useTranslation()
  const running = check.phase === 'running'
  const words = noticeWords(check)
  return (
    <Table cols="minmax(0, 1fr)" label={t('hud.work.check.title')}>
      <TableRow data-check-row={check.phase}>
        <Stack data-wrap="true">
          <span>{t(running ? 'hud.work.check.title' : 'hud.work.check.doneTitle')}</span>
          {running ? <CheckProgress check={check} /> : <Hint>{t(words.key, words.params)}</Hint>}
          {onOpenCheck ? <Cluster><Button variant="ghost" compact data-testid="check-open" onClick={onOpenCheck}>{t('hud.ai.check.open')}</Button></Cluster> : null}
        </Stack>
      </TableRow>
    </Table>
  )
}

export function WorkItems({ onOpenChat, fold = false, check = null, onOpenCheck = null }) {
  const { t } = useTranslation()
  const work = useWorkRecord({ rows: true })
  const { refused, busy, stop } = useWorkActions(work, t)
  const got = work.got
  const items = (got && got.items) || []
  const open = (got && got.open) || []
  const finished = (got && got.finished) || []
  const problem = work.problem ? refusalOf(t, work.problem, 'ws.ops.loadFailed', { codes: { role_required: 'ws.ops.notAllowed' } }) : null
  const counted = !!got && got.running !== null
  return (
    <div role="group" aria-label={t('hud.work.center')} data-testid="work-items" data-running={counted ? got.running : undefined}>
      <Stack>
        {fold && counted ? <SectionHead title={t('hud.work.runningCount', { count: got.running })} />
          : <SectionHead title={t('hud.work.running')} note={!counted ? (problem || work.stale ? undefined : t('ws.ai.loading'))
          : t('hud.work.runningCount', { count: got.running })} />}
        {work.stale && <NotUpdated work={work} t={t} />}
        {check ? <CheckRow check={check} onOpenCheck={onOpenCheck} /> : null}
        {got && !items.length && !check && !work.stale && !problem ? <Hint>{t('hud.work.empty')}</Hint> : null}
        {open.length ? <Rows fold={fold} rows={open} label={t('hud.work.running')} busy={busy}
          onStop={stop} onOpenChat={onOpenChat} /> : null}
        {finished.length ? (
          <>
            <SectionHead title={t('hud.work.finished')} />
            <Rows fold={fold} rows={finished} label={t('hud.work.finished')} busy={busy}
              onStop={stop} onOpenChat={onOpenChat} />
          </>
        ) : null}
        {got && got.cut ? <Hint>{t('hud.work.cut')}</Hint> : null}
        <Refusal value={refused} />
        <Refusal value={problem} />
      </Stack>
    </div>
  )
}
