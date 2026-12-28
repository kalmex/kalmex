// The one reply dot (chat screen slice 1, DESIGN Part 3): the approved price dot (hud/chat/chat.css .chat-cost-dot)
// under a reply, drawn when the stream gives a reason (why this model), a cost or a lookup. Inside its popover:
// the models that answered and what the request cost, from the ledger: `costOf` (requestState.js), the SETTLED LEDGER
// TOTAL of the whole request, the conversation's charges and its work's (S18 - WORK-HANDOFF-S1-FIX M1), read through
// the registry's costs.charges (`request.charged`, or the same read once a work answered: the same read the
// conversation's `look` uses, so the screen and the conversation cannot disagree; S18 - REGISTRY-SLICE-1). Never a part
// of it: while the work runs, or a charge is open, it says not settled yet. A click, a tap or Enter opens its popover
// with the Why words, the models, the cost and what the reply looked up ("Looked up: Costs > charges, your last
// reply"); Escape or a click elsewhere closes it. Nothing recorded shows no cost, never $0.
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, Bar, Dot, Hint, IconButton, Label, Stack, Text } from '../../../lib/kit.js'
import { Popover } from '@kalmex/ui/react'
import { formatMoneyByKind } from '../../../lib/format.js'
import { modelName } from '../../chat/models.js'
import { refusalOf } from '../../../shell/backend/refusal.js'
import { Refusal } from '../../../shell/ui/refusal.jsx'
import { costOf, droppedOf, handoverOf, isFailed, lookupsOf, newModelNote, whyOf } from '../requestState.js'
import { lookedUpLine } from '../lookedUp.js'
import { FlowWindow } from '../../flow/FlowPlaces.jsx'

/** A cost as Usage and spending shows it (lib/format.js formatCost, the app's one cost format: a reply costs fractions
 *  of a cent, never shown as $0.00). Providers bill in US dollars. */
const dollars = (t, usd) => formatMoneyByKind('cost', usd, 'USD', { under: (floor) => t('ws.why.under', { amount: floor }) })
/** Whether a request has a reply dot: a reason, a cost or a lookup; or a choice it could not use (said beside it). */
/** Whether a request has lines of a model that did not answer (its DroppedLines draw something). */
export const hasDropped = (req, state) => {
  const { lines, handed } = newModelNote(state, req)
  return lines.length > 0 || !!handed || (req.routing?.first_token_retried === true && Boolean(req.ack || req.answer))
}
export const hasDot = (req) => !!(whyOf(req) || costOf(req) || lookupsOf(req).length || droppedOf(req).length ||
  handoverOf(req))

/** A choice the reply could not use, said under it in plain words (S10 - MODEL-SELECTOR-M2-FIX; the owner's ruling of
 *  25 Nov: answer with the next model and name it under the reply): the chosen model, why, and the model that
 *  answered, from the recorded routing. Said under the first answer it concerns, and again only when it changes
 *  (requestState.js newModelNote). `instead`: the chosen model that can not be used now, with the one press that keeps the
 *  one that answers (ChatScreen.jsx); under the person's own answers. The model names are the business's data. */
export function DroppedLines({ req, state, instead = null }) {
  const { t } = useTranslation()
  // handed: a model that was not answering, and the model that answered instead
  const { lines, handed } = newModelNote(state, req)
  const retried = !handoverOf(req) && req.routing?.first_token_retried === true && Boolean(req.ack || req.answer)
  if (!lines.length && !handed && !retried) return null
  return (
    <Stack>
      {handed ? (
        <Hint data-testid="chat2-handover" data-wrap-name="">
          {t('models.line.handover', { model: modelName(handed.answered), chosen: modelName(handed.from) })}
        </Hint>
      ) : null}
      {retried ? <Hint data-testid="chat2-first-token-retry">{t('models.line.retryAfterTimeout')}</Hint> : null}
      {lines.map((x, i) => {
        const values = x.recommendation ? { model: modelName(x.answered) }
          : { chosen: modelName(x.model), why: t(`models.dropped.${x.why}`), model: modelName(x.answered) }
        return (
          <Hint key={i} data-testid="chat2-dropped" data-reason={x.why} data-wrap-name="">
            {x.recommendation ? t('reply.model.allowedFallback', values)
              : x.business ? t('models.line.droppedBusiness', values) : t('models.line.dropped', values)}
          </Hint>
        )
      })}
      {lines.length || handed ? <FromNowOn instead={instead} chosen={handed ? handed.from : lines[0].model}
        answered={handed ? handed.answered : lines[0].answered} /> : null}
    </Stack>
  )
}

/** The one press under that line: the model that answered becomes the person's choice. Only while the setting still names the
 *  model the line is about. */
function FromNowOn({ instead, chosen, answered }) {
  const { t } = useTranslation()
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const model = modelName(answered)
  if (saved) return <Hint role="status" data-testid="chat2-from-now-saved" data-wrap-name="">{t('models.quick.fromNowSaved', { model })}</Hint>
  if (!instead?.can || instead.chosen !== chosen || instead.model !== answered) return null
  const press = async () => {
    setBusy(true); setProblem(null)
    try { await instead.save(); setSaved(true) } catch (e) { setProblem(refusalOf(t, e, 'refusal.fallback.modelSave')) } finally { setBusy(false) }
  }
  return (
    <>
      <div data-hud="card-buttons"><Button compact variant="secondary" data-testid="chat2-from-now" disabled={busy} onClick={press}>{t('models.quick.fromNow', { model })}</Button></div>
      <Refusal value={problem} look="hint" />
    </>
  )
}

function amountWords(t, cost) {
  if (cost.open) return t('hud.chat2.costOpen')
  return t(cost.about ? 'hud.chat2.costAbout' : 'hud.chat2.cost', { amount: dollars(t, cost.usd) })
}

export function ReplyDot({ req, rt, backend, mine }) {
  const { t } = useTranslation()
  const dot = useRef(null)
  const [open, setOpen] = useState(false)
  const [steps, setSteps] = useState(false)          // how this answer was made (hud/flow), for the one who asked
  const own = mine && backend && (req.answer || isFailed(req))
  const job = req.answer?.notes?.find(n => n?.key === 'job.ended')?.action_id        // the steps of a job stand under its card
  const reason = whyOf(req)
  const cost = costOf(req)
  const looked = lookupsOf(req)
  if (!reason && !cost && !looked.length && !own) return null
  const label = t('hud.chat2.whyLabel')
  const close = () => { setOpen(false); dot.current?.focus?.({ preventScroll: true }) }
  const models = cost ? cost.models.map(modelName) : []
  const sources = [...new Set(looked.filter(x => x.recorded && x.item.startsWith('source.') && !x.asked?.evidence?.length).map(x => lookedUpLine(t, x)))]
  return (
    <div data-hud="reply-dot" className="hud-kit" style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--k-gap-row)' }}>
      {/* the dot is the kit's Dot (a state mark the kit declares: S28 - CHAT-EXCHANGE-WINDOW fix 2), the button is plain*/}
      <button type="button" ref={dot} className="chat-cost-dot" data-testid="chat2-why" data-reason={reason || undefined}
        data-chosen={req.routing?.chosen ?? undefined} aria-label={label} title={label} aria-expanded={open ? 'true' : 'false'}
        aria-haspopup="dialog" data-dot="kit" onClick={() => (open ? close() : setOpen(true))}><Dot tone="cyan" /></button>
      {sources.length ? <Hint data-testid="chat2-sources"><Data of="business">{sources.join(t('hud.chat2.item.separator'))}</Data></Hint> : null}
      {open ? (
        <Popover anchor={dot.current} onClose={close} side="chat" role="dialog" label={label} data-testid="chat2-why-popover">
          <Stack>
            <Bar><Label>{t('chat.card.costTitle')}</Label><IconButton icon="close" label={t('kit.window.close')} onClick={close} /></Bar>
            {/* a reply handed over says so before who chose the model that answered*/}
            {reason ? <div data-testid="chat2-why-text"><Text>{t(`hud.chat2.why.${reason === 'fallback' ? reason : (req.routing?.chosen || reason)}`)}</Text></div> : null}
            {models.length ? <Hint data-testid="chat2-model">{t('hud.chat2.model', { name: models.join(t('hud.chat2.item.separator')) })}</Hint> : null}
            {cost ? <Hint data-testid="chat2-cost" data-basis={cost.about ? 'estimated' : 'measured'} data-open={cost.open ? 'true' : undefined}>
              {amountWords(t, cost)}
            </Hint> : null}
            {looked.map((x, i) => <Hint key={i} data-testid="chat2-looked" data-item={x.item}>{lookedUpLine(t, x)}</Hint>)}
            {own ? <Button compact variant="secondary" data-testid="chat2-flow" onClick={() => { setOpen(false); setSteps(true) }}>{t(job ? 'hud.flow.job.title' : 'hud.flow.open')}</Button> : null}
          </Stack>
        </Popover>
      ) : null}
      {steps ? <FlowWindow rt={rt} req={req} card={job} backend={backend} onClose={() => { setSteps(false); dot.current?.focus?.({ preventScroll: true }) }} /> : null}
    </div>
  )
}
