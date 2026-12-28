// Where the flow chart stands: under the docked orb while the chat is open and the room there is free, else as a sheet
// over the chat with its close; and in a window from the dot under an answer. The switch is in the modes menu, kept for
// each person in this browser.
import './flow.css'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, Dialog, Hint, Icon, IconButton } from '@kalmex/ui/react'
import { getWorkspacePerson } from '../../lib/workspace.js'
import { isFailed, isMine, jobLife, startedJob } from '../chat2/requestState.js'
import { useSideRoom } from '../chat2/RequestContext.js'
import { seconds } from './flow.js'
import { useAnswerFlow } from './useAnswerFlow.js'
import { AnswerFlow, JobFlow, showCard } from './AnswerFlow.jsx'

const STRIP = 136              // the top of the screen a notice of three lines may take
const place = () => 'kalmex.hud.flow.' + (getWorkspacePerson() || '')

/** [on, set]: on where there is room for it beside the chat, off where it would cover the chat, until the person says
 *  otherwise (owner, 27 Dec: on a new Kalmex it never showed up).*/
export function useFlowSwitch() {
  const room = useSideRoom()
  const [said, setOn] = useState(() => { try { return { 1: true, 0: false }[localStorage.getItem(place())] ?? null } catch { return null } })
  const on = said ?? room
  const set = useCallback((next) => { setOn(next); try { localStorage.setItem(place(), next ? '1' : '0') } catch { /* private mode */ } }, [])
  return [on, set]
}

/** The background jobs of this chat its author said yes to, oldest first: [{ card, title }]. */
const jobsOf = (rt) => rt.state.order.flatMap(id => (isMine(rt.state.requests[id], rt.me) && rt.state.requests[id].actions) || [])
  .filter(a => startedJob(a))
  .map(a => ({ card: a.action_id, title: a.fields.find(f => f.key === 'title')?.value || a.title, works: jobLife(a.job).open }))

/** The newest answer of this chat, live, or a job of it: what works now comes to the front, and the person may choose. */
function Newest({ rt, backend, onCard }) {
  const { t } = useTranslation()
  const rid = rt.state.order.findLast(id => isMine(rt.state.requests[id], rt.me) && rt.state.requests[id].origin !== 'schedule')
  const req = rid && rt.state.requests[rid]
  const over = !!req && (!!req.answer || isFailed(req))
  const [front, setFront] = useState(null)              // the card of a job, or null: the newest answer
  // a job stands here while it works, or while it is looked at until the next message; after that its place is Work and reports
  const jobs = jobsOf(rt).filter(j => j.works || j.card === front).slice(-3)
  const chosen = useRef(null)                           // the message at which the person chose
  // the job that made a step last: its number of steps grows with each
  const live = jobs.findLast(j => rt.state.steps?.[j.card])
  const made = live ? Object.keys(rt.state.steps[live.card]).length : 0
  useEffect(() => { setFront(null) }, [rid])
  useEffect(() => { if (made && over && chosen.current !== rid) setFront(live.card) }, [made, live?.card, over]) // eslint-disable-line react-hooks/exhaustive-deps
  const choose = (card) => { chosen.current = rid; setFront(card) }
  if (!req) return <div className="hud-flow__empty"><Hint>{t('hud.flow.empty')}</Hint></div>
  const job = jobs.find(j => j.card === front)
  return (
    <>
      {jobs.length ? <div className="hud-flow-tabs" role="group" aria-label={t('hud.flow.job.tabs')}>
        {[{ card: null, name: t('hud.flow.job.answer') }, ...jobs.map(j => ({ card: j.card, name: t('hud.flow.job.name', { title: j.title }) }))].map(x => (
          <button key={x.card || 'answer'} type="button" aria-pressed={(job?.card ?? null) === x.card ? 'true' : 'false'} title={x.name}
            data-testid={x.card ? 'flow-tab-job' : 'flow-tab-answer'} onClick={() => choose(x.card)}><Data of="business">{x.name}</Data></button>))}
      </div> : null}
      {job ? <JobFlow key={job.card} rt={rt} card={job.card} backend={backend} live onCard={onCard} />
        : <AnswerFlow key={rid} rt={rt} req={req} backend={backend} live onCard={onCard} onJob={choose} />}
    </>
  )
}

function StepCount({ req, rt, backend, t }) {
  const flow = useAnswerFlow({ backend, cid: rt.cid, req, live: rt.state.steps?.[req.id] })
  if (!flow.steps?.length) return null
  return <i>{t('hud.chat2.requests.steps', { count: flow.steps.length })}
    {flow.record?.ms != null && ', ' + seconds(t, flow.record.ms)}</i>
}

/** The way to the steps from the sheet of the cards, on a screen where that sheet stands in their place. */
export function FlowLine({ rt, backend }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const rid = rt.state.order.findLast(id => isMine(rt.state.requests[id], rt.me) && rt.state.requests[id].origin !== 'schedule')
  return <>
    <Button variant="link" data-cb-made="" aria-expanded={open} onClick={() => setOpen(true)}>
      <Icon name="share" /><span>{t('hud.flow.title')}</span>
      {rid && <StepCount key={rid} req={rt.state.requests[rid]} rt={rt} backend={backend} t={t} />}
      <span className="cb-turn cb-turn--up"><Icon name="down" /></span>
    </Button>
    {open && <Dialog id="chat-steps" title={t('hud.flow.title')} onClose={() => setOpen(false)} reading>
      <div className="hud-flow-window"><Newest rt={rt} backend={backend}
        onCard={id => { setOpen(false); setTimeout(() => showCard(id), 60) }} /></div>
    </Dialog>}
  </>
}

export function FlowUnderOrb({ rt, backend }) {
  const { t } = useTranslation()
  if (!useSideRoom()) return null
  return (
    <section className="hud-flow-place hud-kit" data-hud="flow" aria-label={t('hud.flow.title')}>
      <Newest rt={rt} backend={backend} />
    </section>
  )
}

/** Over the chat, above its text box, on a screen without room under the orb. */
export function FlowSheet({ rt, backend, onClose, phone = false }) {
  const { t } = useTranslation()
  const room = useSideRoom()
  const over = useRef(null)
  // never higher than the chat on a phone, or into the strip of the notices and the corner above the orb
  useLayoutEffect(() => {
    const at = over.current
    if (!at) return undefined
    const panel = at.parentElement
    const fit = () => at.style.setProperty('--hud-flow-room', `${Math.floor(at.getBoundingClientRect().top - (phone ? panel.getBoundingClientRect().top + 8 : STRIP))}px`)
    fit()
    const watch = new ResizeObserver(fit)
    watch.observe(panel)
    if (at.nextElementSibling) watch.observe(at.nextElementSibling)
    window.addEventListener('resize', fit)
    return () => { watch.disconnect(); window.removeEventListener('resize', fit) }
  }, [phone, room])
  if (room) return null
  return (
    <div className="hud-flow-over" ref={over}>
      <section className="hud-flow-sheet hud-kit" data-hud="flow-sheet" aria-label={t('hud.flow.title')}
        onKeyDown={e => { if (e.key === 'Escape' && !e.defaultPrevented) { e.preventDefault(); e.stopPropagation(); onClose() } }}>
        <header><h2>{t('hud.flow.title')}</h2>
          <IconButton icon="close" label={t('hud.flow.close')} title={t('hud.flow.close')} data-testid="flow-close" onClick={onClose} /></header>
        <Newest rt={rt} backend={backend} onCard={id => { onClose(); setTimeout(() => showCard(id), 60) }} />
      </section>
    </div>
  )
}

/** From the dot under an answer, or from the card of a job (`card`), also days later. */
export function FlowWindow({ rt, req, card, backend, onClose }) {
  const { t } = useTranslation()
  const [job, setJob] = useState(card || null)
  const toCard = (id) => { onClose(); setTimeout(() => showCard(id), 60) }
  return (
    <Dialog id="answer-flow" title={t(job ? 'hud.flow.job.title' : 'hud.flow.title')} onClose={onClose} onBack={job && !card ? () => setJob(null) : undefined}
      reading data-testid="flow-window">
      <div className="hud-flow-window">{job ? <JobFlow rt={rt} card={job} backend={backend} onCard={toCard} />
        : <AnswerFlow rt={rt} req={req} backend={backend} onCard={toCard} onJob={setJob} />}</div>
    </Dialog>
  )
}
