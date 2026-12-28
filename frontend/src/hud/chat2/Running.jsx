// Running work: a background job, and an answer still being written after the person wrote on. It is drawn in the
// exchange that asked for it, as the line between the two speakers (the kit's ExchangeSteps), and nowhere else. The
// request, its Stop and the steps all come from the open chat.
import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Dot, ExchangeLine, ExchangeSteps } from '../../lib/kit.js'
import { Hint } from '@kalmex/ui/react'
import { FlowWindow } from '../flow/FlowPlaces.jsx'
import { isRunning, liveSteps, titleOf } from '../flow/flow.js'
import { useJobFlow } from '../flow/useAnswerFlow.js'
import { canStopAnswer, isMine, jobLife, startedJob, waitsForReplyOf } from './requestState.js'
import { placesOf } from './useChatRuntime.js'
import { useActionPosts } from './useActionPosts.js'

export function isLiveJob(action) {
  return startedJob(action) && jobLife(action.job).open
}

export function writtenOn(rt, req) {
  return rt.rows.some(row => !row.late && row.request.seq > req.seq && row.request.origin !== 'schedule' && isMine(row.request, rt.me))
    || rt.outboxRows.some(row => row.line === 'sending' && !row.of.adopted)
}

/** An answer still being written while the person already wrote on: its line carries the steps and the Stop. */
export function runsBehind(rt, req) {
  return canStopAnswer(rt.state, req.id, { me: rt.me }) && writtenOn(rt, req)
}

export function runningOf(rt) {
  const { state, me } = rt
  const items = []
  for (const { request: req, late } of rt.rows) {
    if (late || !isMine(req, me) || rt.head?.marks?.some(m => m.kind === 'erased' && m.turn_id === req.id)) continue
    for (const action of req.actions || []) {
      if (!isLiveJob(action)) continue
      const id = action.action_id
      items.push({ id, req, action, title: action.fields.find(f => f.key === 'title')?.value || action.title,
        steps: liveSteps(state.steps?.[id], false) })
    }
    if (runsBehind(rt, req)) {
      const { answerStop: stop } = placesOf(state, req, rt.out, me)
      if (!stop) continue
      items.push({ id: req.id, req, stop, title: req.message, steps: liveSteps(state.steps?.[req.id], false) })
    }
  }
  return items
}

const Running = createContext(null)

// A job can be running in another process. Until this stream carries its steps,
// use the chart's existing read, once per job for the whole screen.
function JobRecord({ backend, id, setRecords }) {
  const { record } = useJobFlow({ backend, card: id })
  useEffect(() => {
    if (record) setRecords(old => ({ ...old, [id]: record.steps }))
    return () => setRecords(old => {
      if (!old[id]) return old
      const next = { ...old }
      delete next[id]
      return next
    })
  }, [id, record, setRecords])
  return null
}

export function RunningProvider({ items, backend, children }) {
  const [records, setRecords] = useState({})
  const posts = useActionPosts([], true, backend)
  return <Running.Provider value={{ items, controls: posts, records }}>
    {items.filter(item => item.action && !item.steps.length).map(item =>
      <JobRecord key={item.id} backend={backend} id={item.id} setRecords={setRecords} />)}
    {children}
  </Running.Provider>
}

// A plan is not a count of tool calls: only the steps received so far are drawn, and no number of steps is promised.
function progressOf({ action, req, steps, id }, records, t) {
  const life = action && jobLife(action.job)
  const chart = steps.length ? steps : records[id] || []
  const waits = life?.waiting || (!action && waitsForReplyOf(req))
  if (waits) {
    return { words: t(life ? life.job.card : 'hud.chat2.afterReply'),
      pieces: chart.map(step => (isRunning(step) ? { n: step.n, state: life ? 'waiting' : 'still' } : step)) }
  }
  const current = chart.findLast(isRunning)
  const words = current ? t('hud.chat2.running.step', { n: current.n }) + ': ' + titleOf(t, current) : t(life?.job?.card || 'hud.chat2.doing.other')
  return { words, pieces: chart, runs: true }
}

/** The line between the person's words and Kalmex's answer: the steps of the work asked for here while it runs, else the
 *  plain line. How the work stands is only heard. */
export function RunningLine({ req, rt, backend, t }) {
  const running = useContext(Running)
  const [opened, setOpened] = useState(null)
  const focused = useRef(null)
  const items = running?.items.filter(item => item.req.id === req.id) || []
  const now = items.map(item => item.id).join()
  useLayoutEffect(() => {
    // the work ended under the keyboard's focus: the person stays at this exchange
    if (!focused.current || focused.current.isConnected) return
    focused.current = null
    if (document.activeElement === document.body) document.getElementById('chat2-request-' + req.id)?.focus({ preventScroll: true })
  }, [now, req.id])
  return <>
    {!items.length && <ExchangeLine />}
    {items.map(item => {
      const { id, action, stop, title } = item
      const { words, pieces, runs } = progressOf(item, running.records, t)
      const { controls: posts } = running
      const press = action ? { id: 'chat2-job-stop', disabled: posts.pending(action), onPress: () => posts.post(action, 'job', { do: 'stop' }) }
        : stop.buttons.includes('stop') && { id: 'chat2-stop', disabled: !!stop.disabled, onPress: () => rt.actions.stop(id) }
      return <ExchangeSteps key={id} data-running-id={id} data-steps-id={action ? 'chat2-job-flow' : 'chat2-answer-flow'}
        steps={pieces} still={!runs} label={t('hud.flow.job.open')} about={title} said={action ? title + ': ' + words : words}
        onFocus={e => { focused.current = e.target }} onBlur={e => { if (e.relatedTarget) focused.current = null }}
        onOpen={() => setOpened({ card: action?.action_id })} stop={press && { ...press, label: t('hud.chat2.stop') }} />
    })}
    {opened && <FlowWindow rt={rt} backend={backend} req={req} card={opened.card} onClose={() => setOpened(null)} />}
  </>
}

/** A Stop of a job that did not get through. That of an answer has its own line (RequestRow). */
export function StopFailed({ req, t }) {
  const running = useContext(Running)
  return running?.items.some(item => item.action && item.req.id === req.id && running.controls.error(item.action))
    ? <Hint role="alert" data-wrap data-testid="chat2-job-stop-failed">{t('hud.work.stopFailed')}</Hint> : null
}

/** How much runs, in the bar over a phone's text box. */
export function RunningCount({ items, t }) {
  if (!items.length) return null
  return <span className="cb-bar__run"><Dot tone="cyan" pulse lead />
    {t(items.every(item => item.action) ? 'hud.chat2.running.jobs' : 'hud.work.runningCount', { count: items.length })}
  </span>
}
