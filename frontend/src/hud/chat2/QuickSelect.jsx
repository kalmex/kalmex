// THE QUICK SELECT: a small button beside Send with
// the reply model's name, opening a kit Popover above it (the composer is at the bottom). It lists, for each kind of
// work a reader honours, only the models ready for it, of its class (light for replies, heavy for jobs) and allowed
// to this person, each with its price per reply or job; picking one saves it at once for this chat and future chats (PUT
// /models/chats/{cid}/{kind}). When switching would re-read a warm, long chat (warning W8) it asks first, with the
// line and two buttons. While the chosen model can not be used it names it with the one that answers now, and offers to
// keep that one. It draws only GET /models (services/ai/model_view.py; `view`, read by the chat) and keeps no list of its
// own; the full menu (Settings, AI models) opens from "AI models". The button stays on screen and pressed while it is open.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DoneLight, Data, Button, Popover, Menu, MenuItem, SectionHead, Chip, Note, Hint, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { refusalOf } from '../../shell/backend/refusal.js'
import { Refusal } from '../../shell/ui/refusal.jsx'
import { announceAiChange, watchAiChanges } from '../../shell/workspace/aiState.js'
import { createModelsClient } from '../../shell/workspace/modelsClient.js'
import { buttonWords, costText, kindName, kindOf, labelOf, ownModel, providerName, quickSections, rowOf, warningLines } from '../../shell/workspace/modelChoice.js'
import { MovedNotes } from '../../shell/workspace/MovedNotes.jsx'
import { useKept } from './chatKeep.js'
import { DROPPED_REASONS } from './requestState.js'

export { buttonWords }

/** A row's note: its price for one reply or job when Kalmex measured it, else its provider (prices per million tokens
 *  are the full menu's; the quick select stays one short line per model, design 7.1). */
function unitCost(t, view, kind, model) {
  const row = rowOf(view, model)
  return row && row.cost && row.cost[kind] != null ? costText(t, view, kind, model) : providerName(view, row && row.provider)
}

/** The one model view (GET /models) for a chat, read again when `again` changes. */
export function useModelView(client, chat, again) {
  const [answer, setAnswer] = useState(null)
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    if (!chat || typeof window === 'undefined') return undefined
    const reload = () => setRevision((s) => s + 1)
    return watchAiChanges(reload)
  }, [chat])
  useEffect(() => {
    if (!chat) return undefined
    let active = true
    client.view(chat).then(view => {
      if (active) setAnswer({ client, chat, view })
    }).catch(() => {})
    return () => { active = false }
  }, [client, chat, again, revision])
  return answer?.client === client && answer.chat === chat ? answer.view : null
}

// No usable AI at all (no key, a refused key, an account out of credit): the model button says what repairs it.

/** `view`: the chat's model view; `onRead`: read it again; `instead`: the chosen model that can not be used and the one that
 *  answers, with `save` (ChatScreen.jsx), or null. */
export function QuickSelect({ backend, chat, view, onRead, instead = null, onAll, ai = null }) {
  const { t } = useTranslation()
  const client = useMemo(() => createModelsClient({ backend }), [backend])
  const button = useRef(null)
  // open or closed is kept in the chat's one store (chatKeep.js): the switch between the HUD and the phone page keeps the
  // menu open. Opened on a new screen, it is drawn once its button is there.
  const [open, setOpen] = useKept('modelMenu', false)
  const [anchored, setAnchored] = useState(false)
  useLayoutEffect(() => { if (open && button.current && !anchored) setAnchored(true) }, [open, anchored])
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const [done, setDone] = useState(false)             // a pick really saved: the done light shows in the menu
  const [confirm, setConfirm] = useState(null)        // { kind, model, line }: W8 asks before switching
  const words = buttonWords(t, view, ai)
  const sections = quickSections(view)
  // The person's own model is a row like every other one, and the last choice counts wherever it was made: picking another model makes the
  // own one a guide again, picking the own one gives it everything (owner, 27 Dec: Gemini had the tick and qwen went on answering)
  const mine = ai?.local?.model ? String(ai.local.model).replace(/^local:/, '') : null
  const mineOn = !!mine && ownModel(view, ai) === mine
  const mineIn = (s) => mineOn && (s.kind === 'conversation' || (!s.personal && !s.own))
  const own = !mineOn && sections.some((s) => s.own)

  async function save(work, { quiet = false } = {}) {
    setBusy(true); setProblem(null); setConfirm(null); setDone(false)
    try { await work(); if (!quiet) setDone(true) } catch (e) {
      setProblem(refusalOf(t, e, 'refusal.fallback.modelSave'))
    } finally { setBusy(false) }
  }
  function choose(kind, model) {
    const w = warningLines(t, view, kind, model, 'chat').find((x) => x.code === 'switch_cache')
    if (w) { setConfirm({ kind, model, line: w.text }); return }
    save(() => pick(kind, model))
  }
  const pick = async (kind, model) => { await client.pick('chat', kind, model, chat); announceAiChange() }
  const warned = `kalmex.local.warned:${ai?.local?.model}`          // the same yes as in AI models (LocalModelBlock.jsx): asked once
  const useMine = async () => {
    try { localStorage.setItem(warned, '1') } catch { /* private mode */ }
    await pick('conversation', `local:${mine}`)
  }
  function chooseMine(kind) {
    // for jobs it is on already: only the pick of another model for them goes
    if (kind !== 'conversation') { save(() => Promise.all([client.unpick('chat', kind, chat), client.unpick('person', kind)])); return }
    let known = false
    try { known = localStorage.getItem(warned) === '1' } catch { /* asked again */ }
    if (known) save(useMine)
    else setConfirm({ mine: true, kind, line: t('ws.ai.local.warn') })
  }
  const reset = () => Promise.all(sections.filter((s) => s.own).map((s) => client.unpick('chat', s.kind, chat)))
  // Use my default is a switch too: in a warm, long chat it asks first, as a pick does
  function useDefault() {
    const replies = sections.find((s) => s.own && s.kind === 'conversation')
    const w = replies && replies.fallback ? warningLines(t, view, 'conversation', replies.fallback, 'chat').find((x) => x.code === 'switch_cache') : null
    if (w) { setConfirm({ kind: 'conversation', model: replies.fallback, line: w.text, reset: true }); return }
    save(reset)
  }
  const current = (kind) => (kind === 'conversation' && instead?.chosen) || (kindOf(view, kind) || {}).resolved?.model
  if (ai && ai.state === 'no_key') {
    return ai.can_add_key
      ? <Button variant="main" compact vanish={false} data-testid="chat-add-key-button" onClick={() => onAll?.()}>{t('hud.ai.chat.addAi')}</Button>
      : <span data-testid="chat-no-ai"><Hint>{t('hud.ai.chat.noAi')}</Hint><Hint>{t('hud.ai.chat.askOwner')}</Hint></span>
  }
  return (
    <>
      <span data-hud="model-choice">
      <Button ref={button} variant="ghost" compact vanish={false} aria-expanded={open ? 'true' : 'false'}
        aria-haspopup="dialog" title={words.text} aria-label={words.aria} data-testid="chat-model" data-line-data="business" disabled={!view}
        onClick={() => { if (!open) { onRead(); setDone(false) } setOpen(v => !v) }}><Data of="business">{words.text}</Data></Button>
      {instead && words.instead ? <span data-testid="chat-model-instead"><Chip state="needs"><Data of="business">{words.instead}</Data></Chip></span>
        : own ? <Chip state="info">{t('models.quick.thisChat')}</Chip> : null}
      </span>
      {open && button.current ? (
        <Popover anchor={button.current} onClose={() => setOpen(false)} grow="start" label={t('models.quick.title')} minWidth="min(390px, calc(100vw - 24px))"
          data-hud="model-menu" data-testid="chat-model-popover">
          {confirm ? (
            <div role="group" aria-label={t('models.quick.title')} data-testid="chat-model-confirm">
              <Note>{confirm.line}</Note>
              <WindowFoot plain away={<QuietButton disabled={busy} onClick={() => setConfirm(null)}>
                  {t('models.quick.keep', { model: labelOf(view, current(confirm.kind)) })}</QuietButton>}>
                <Button variant="main" vanish={false} disabled={busy}
                  onClick={() => save(confirm.reset ? reset : confirm.mine ? useMine : () => pick(confirm.kind, confirm.model))}>
                  {t(confirm.mine ? 'ws.ai.local.warnConfirm' : 'models.quick.switch')}</Button>
              </WindowFoot>
            </div>
          ) : (
            <>
              {instead ? (
                <div role="group" aria-label={words.aria} data-testid="chat-model-instead-note">
                  <Note>{t('models.quick.insteadWhy', { chosen: labelOf(view, instead.chosen), model: labelOf(view, instead.model),
                    why: t(`models.dropped.${DROPPED_REASONS.includes(instead.why) ? instead.why : 'other'}`) })}</Note>
                  {instead.can ? <Button variant="main" vanish={false} disabled={busy} data-testid="chat-model-from-now"
                    onClick={() => save(instead.save)}>{t('models.quick.fromNow', { model: labelOf(view, instead.model) })}</Button> : null}
                </div>
              ) : null}
              {sections.length ? null : <Hint>{t('models.quick.firstMessage')}</Hint>}
              <MovedNotes view={view} here busy={busy} onSeen={(id) => save(() => client.closeMoved(id), { quiet: true })} />
              {sections.map((s) => (
                <div key={s.kind} role="group" aria-label={kindName(t, s.kind)} data-kind={s.kind}>
                  <SectionHead title={kindName(t, s.kind)} />
                  {s.models.length || mine ? (
                    <Menu label={kindName(t, s.kind)}>
                      {mine && (s.kind === 'conversation' || mineOn) ? (
                        <MenuItem pressed={mineIn(s)} note={t('ws.ai.local.rowName')} data-model="local" data-wrap-name=""
                          onClick={busy || mineIn(s) ? undefined : () => chooseMine(s.kind)}><Data of="business">{mine}</Data></MenuItem>
                      ) : null}
                      {s.models.map((m) => (
                        <MenuItem key={m} pressed={!mineIn(s) && m === s.current && !s.skipped} note={unitCost(t, view, s.kind, m)} data-model={m} data-wrap-name=""
                          onClick={busy || (!mineIn(s) && m === s.current && m === s.personal) ? undefined : () => choose(s.kind, m)}>
                          <Data of="business">{labelOf(view, m)}</Data>
                        </MenuItem>
                      ))}
                    </Menu>
                  ) : <Hint>{t('models.noneReady', { kind: kindName(t, s.kind) })}</Hint>}
                </div>
              ))}
              <Menu label={t('models.quick.title')}>
                {own ? <MenuItem icon="undo" onClick={busy ? undefined : useDefault} data-testid="chat-model-default">
                  {t('models.quick.useDefault', { model: labelOf(view, (sections.find((s) => s.kind === 'conversation') || {}).fallback) })}</MenuItem> : null}
                {onAll ? <MenuItem icon="dots" onClick={() => { setOpen(false); onAll() }} data-testid="chat-model-all">
                  {t('models.quick.all')}</MenuItem> : null}
              </Menu>
            </>
          )}
          {done && !confirm ? <DoneLight>{t('models.saved')}</DoneLight> : null}
          <Refusal value={problem} />
        </Popover>
      ) : null}
    </>
  )
}
