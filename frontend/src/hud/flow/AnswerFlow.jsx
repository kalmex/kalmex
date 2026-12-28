// How one answer was made: the flow chart (the kit's FlowChart) and, on a press, the opened step beside or under it.
// One part for the live view under the orb, the sheet on a narrow screen and the dot under an answer; a background job
// can draw with it too (StepsView: steps in, no request needed).
import './flow.css'
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, Field, FlowChart, Hint, IconButton, useKalmex, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { DocumentLink } from '../../lib/kit.js'
import { refusal } from '../../shell/backend/refusal.js'
import { Refusal, toastRefusal } from '../../shell/ui/refusal.jsx'
import { jobLife, startedJob } from '../chat2/requestState.js'
import { costOf, isRunning, partsOf, rowsOf, seconds, stepState, stepWord, textOf, titleOf } from './flow.js'
import { KalmexWords } from '../chat2/rows/KalmexWords.jsx'
import { useAnswerFlow, useJobFlow } from './useAnswerFlow.js'

const still = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

/** The seconds of a running step, counted here; `ran`: how long it already ran when this screen heard of it. */
function Ticking({ ran = 0 }) {
  const { t } = useTranslation()
  const from = useRef(performance.now() - ran)
  const [now, setNow] = useState(ran)
  useEffect(() => {
    const id = setInterval(() => setNow(performance.now() - from.current), still() ? 1000 : 100)
    return () => clearInterval(id)
  }, [])
  return seconds(t, now)
}

function Wrong({ step, remarks, onKeep }) {
  const { t } = useTranslation()
  const [text, setText] = useState(null)
  const [state, setState] = useState('')
  const box = useRef(null)
  useEffect(() => { if (text === '') box.current?.focus() }, [text])
  const keep = async (event) => {
    event.preventDefault()
    if (!text.trim() || state === 'busy') return
    setState('busy')
    if (await onKeep(step.n, text.trim())) { setText(null); setState('') } else setState('failed')
  }
  return (
    <div className="hud-flow__wrong">
      {remarks.map((r, i) => <p key={i} data-testid="flow-remark"><b>{t('hud.flow.wrong.said')}</b> <Data of="person">{r.text}</Data></p>)}
      {text === null ? <Button compact variant="ghost" data-testid="flow-wrong" onClick={() => setText('')}>{t('hud.flow.wrong.button')}</Button> : (
        <form onSubmit={keep}>
          <Field ref={box} label={t('hud.flow.wrong.label')} placeholder={t('hud.flow.wrong.label')} value={text} maxLength={500}
            data-testid="flow-wrong-text" onChange={e => setText(e.target.value)} />
          <WindowFoot plain away={<QuietButton onClick={() => { setText(null); setState('') }}>{t('hud.flow.wrong.cancel')}</QuietButton>}>
            <Button variant="main" compact type="submit" disabled={!text.trim() || state === 'busy'} data-testid="flow-wrong-keep">{t('hud.flow.wrong.keep')}</Button>
          </WindowFoot>
          <Hint>{t('hud.flow.wrong.where')}</Hint>
          {state === 'failed' ? <Refusal value={refusal(t, 'hud.flow.wrong.failed')} look="inline" /> : null}
        </form>
      )}
    </div>
  )
}

function Part({ part }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  return (
    <section className="hud-flow__part" data-part={part.key} data-mark={part.mark}>
      <h4>{part.title}</h4>
      {(part.quote || []).map((q, i) => <blockquote key={i}><Data of="model">{q}</Data></blockquote>)}
      {part.words ? <KalmexWords text={part.words} /> : null}
      {(part.lines || []).map((line, i) => <p key={i} dir="auto">{line}</p>)}
      {part.pairs ? <dl>{part.pairs.map(([k, v], i) => <div key={i}><dt>{k}</dt><dd dir="auto">{v}</dd></div>)}</dl> : null}
      {part.links ? <ul>{part.links.map((x, i) => <li key={i}><span>{x.kindWord}</span>{' '}
        {/^https:\/\//.test(x.url || '') ? <DocumentLink href={x.url}>{x.label}</DocumentLink> : <Data of="business">{x.label}</Data>}</li>)}</ul> : null}
      {part.text ? <>
        <Button compact variant="ghost" aria-expanded={open ? 'true' : 'false'} onClick={() => setOpen(o => !o)}>{t(open ? 'hud.flow.given.hide' : 'hud.flow.given.read')}</Button>
        {open ? <pre data-testid="flow-instruction">{part.text}</pre> : null}
      </> : null}
    </section>
  )
}

function Opened({ id, step, steps, about, onClose, onCard, onJob, onKeep }) {
  const { t } = useTranslation()
  const head = useRef(null)
  useEffect(() => { head.current?.focus({ preventScroll: true }) }, [step.n])
  const card = step.kind === 'card' && about.actions?.[step.action_id]
  return (
    <section id={id} className="hud-flow__opened" aria-labelledby={id + '-t'} data-testid="flow-step" data-kind={step.kind}
      onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onClose() } }}>
      <header>
        <h3 id={id + '-t'} ref={head} tabIndex={-1}>{titleOf(t, step, about.actions)}</h3>
        <span data-state={stepState(step, about.actions)}>{stepWord(t, step, about.actions)}</span>
        <IconButton icon="close" label={t('hud.flow.back')} title={t('hud.flow.back')} data-testid="flow-back" onClick={onClose} />
      </header>
      <div className="hud-flow__parts">
        {partsOf(t, step, steps, about).map(part => <Part key={step.n + part.key} part={part} />)}
        {card && onCard ? <Button compact variant="secondary" data-testid="flow-card" onClick={() => onCard(step.action_id)}>{t('hud.flow.card.show')}</Button> : null}
        {startedJob(card) && onJob ? <Button compact variant="secondary" data-testid="flow-job"
          onClick={() => onJob(step.action_id)}>{t('hud.flow.job.show')}</Button> : null}
        {onKeep ? <Wrong key={step.n} step={step} remarks={(about.record?.remarks || []).filter(r => r.step === step.n)} onKeep={onKeep} /> : null}
      </div>
    </section>
  )
}

/** The chart of these steps with its opened step and its foot. `about`: { actions, record, message, answer }. */
export function StepsView({ steps, about, live = false, onCard, onJob, onKeep }) {
  const { t } = useTranslation()
  const { toast } = useKalmex()
  const id = 'flow' + useId().replace(/:/g, '')
  const [picked, setPicked] = useState(null)
  const root = useRef(null)
  const place = useRef(null)
  const above = useRef(false)              // the person reads further up: the chart does not run away from them
  const moved = useRef(-Infinity)          // when they last moved it themselves: a scroll of the chart's own is not theirs
  const felt = () => { moved.current = performance.now() }
  const step = steps.find(s => String(s.n) === picked)
  const rows = useMemo(() => rowsOf(t, steps, about).map(r => ({ ...r, nodes: r.nodes.map(n => (isRunning(n)
    ? { ...n, time: <Ticking key={n.key} ran={n.step.ran} /> } : n)) })), [t, steps, about])
  const newest = steps.length ? steps.at(-1).n : 0
  useEffect(() => {
    const el = place.current
    if (live && el && !above.current && !picked) el.scrollTo?.({ top: el.scrollHeight, behavior: still() ? 'auto' : 'smooth' })
  }, [live, newest, picked, about.record])
  // the opened step stays in sight when its lines take part of the room
  useEffect(() => {
    if (picked) root.current?.querySelector(`[data-flow-node="${picked}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [picked])
  const close = () => {
    const node = root.current?.querySelector(`[data-flow-node="${picked}"]`)
    setPicked(null)
    node?.focus({ preventScroll: true })
  }
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(textOf(t, { ...about, steps }))
      toast(t('hud.flow.copied'))
    } catch { toastRefusal(toast, refusal(t, 'hud.flow.copyFailed')) }
  }
  const { record } = about
  const job = record?.job ? jobLife(record.job) : null
  return (
    <div className="hud-flow" ref={root} data-testid="flow" data-open={step ? 'true' : undefined}>
      <div className="hud-flow__chart" ref={place} onWheel={felt} onTouchMove={felt} onPointerDown={felt} onKeyDown={felt} onScroll={e => {
        const el = e.currentTarget
        if (performance.now() - moved.current < 1000) above.current = el.scrollHeight - el.scrollTop - el.clientHeight > 60
      }}>
        <FlowChart rows={rows} label={t(about.record?.job ? 'hud.flow.job.title' : 'hud.flow.title')} picked={picked} controls={id} live={live}
          onPick={node => (picked === node.key ? close() : setPicked(node.key))} />
      </div>
      {step ? <Opened id={id} step={step} steps={steps} about={about} onClose={close} onCard={onCard} onJob={onJob} onKeep={record ? onKeep : null} /> : null}
      {record ? (
        <footer>
          <span data-testid="flow-total">{job?.job ? t(job.job.steps) + '. ' : ''}{job?.open ? null : t('hud.flow.total', { time: seconds(t, record.ms),
            cost: costOf(t, record) })}</span>
          <IconButton icon="copy" label={t('hud.flow.copy')} title={t('hud.flow.copy')} data-testid="flow-copy" onClick={copy} />
        </footer>
      ) : null}
    </div>
  )
}

/** The way from a step to its card in the chat. */
export function showCard(actionId) {
  const line = [...document.querySelectorAll('[data-records]')].find(el => JSON.parse(el.dataset.records).includes(actionId))
  if (line && line.getAttribute('aria-expanded') !== 'true') line.click()
  requestAnimationFrame(() => focusCard(actionId))
}

function focusCard(actionId) {
  const card = document.querySelector(`[data-action-id="${CSS.escape(actionId)}"]`)
  const target = card || document.querySelector(`[data-record="${CSS.escape(actionId)}"]`)
  if (!target) return
  target.scrollIntoView({ block: 'center', behavior: still() ? 'auto' : 'smooth' })
  const control = target.querySelector('button:not(:disabled), a[href]')
  control?.focus({ preventScroll: true })
}

/** One answer of the chat. `rt`: the chat's runtime (hud/chat2/useChatRuntime.js). */
export function AnswerFlow({ rt, req, backend, live = false, onCard = showCard, onJob }) {
  const { t } = useTranslation()
  const flow = useAnswerFlow({ backend, cid: rt.cid, req, live: rt.state.steps?.[req.id] })
  const about = useMemo(() => ({ record: flow.record, message: req.message, answer: req.answer?.text,
    actions: Object.fromEntries((req.actions || []).map(a => [a.action_id, a])) }), [flow.record, req])
  if (!flow.steps.length) {
    const word = !flow.over || flow.status === 'waiting' ? 'hud.flow.loading' : flow.status === 'none' ? 'hud.flow.none' : 'hud.flow.unread'
    return <div className="hud-flow__empty" role="status"><Hint>{t(word)}</Hint>
      {flow.status === 'unread' ? <Button compact variant="ghost" onClick={flow.retry}>{t('hud.flow.again')}</Button> : null}</div>
  }
  return <StepsView steps={flow.steps} about={about} live={live} onCard={onCard} onJob={onJob} onKeep={flow.remark} />
}

/** A background job of this chat, by the card that started it: one chart, from the yes to the result. */
export function JobFlow({ rt, card, backend, live = false, onCard = showCard }) {
  const { t } = useTranslation()
  const { requests } = rt.state
  const flow = useJobFlow({ backend, card, live: rt.state.steps?.[card], said: Object.values(requests).filter(r => r.answer).length })
  const about = useMemo(() => ({ record: flow.record, message: '', answer: flow.record?.job?.result,
    actions: Object.fromEntries(Object.values(requests).flatMap(r => r.actions || []).map(a => [a.action_id, a])) }), [flow.record, requests])
  if (!flow.steps.length) {
    return <div className="hud-flow__empty" role="status"><Hint>{t(flow.status === 'none' ? 'hud.flow.job.none' : 'hud.flow.loading')}</Hint></div>
  }
  return <StepsView steps={flow.steps} about={about} live={live} onCard={onCard} onKeep={flow.remark} />
}
