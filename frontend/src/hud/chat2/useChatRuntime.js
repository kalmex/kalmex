// The one source of the chat screen's rows: the open chat, the runtime's stream folded
// into its state (requestState.js), the outbox of everything this screen sends (requestStream.js createOutbox, read
// through useSyncExternalStore, never copied), the warm ping, the Checking line of the newest message, the orb's chat
// signal and the activity the orb and status bar read. Every press acts only as the look of its
// place says (outgoing.js pressOf), read again from the outbox's view at the moment of the press (two fast presses:
// the second sees the first). The screen keeps only UI state (the draft, attachments, an opened result).
//
// There is one conversation path: no switch, no old reply route. A chat is created on the runtime (POST
// /brain/v2/chats, chatsClient.js); the chat list, the name and the chat to open first are the history's reads.
import { createConnectionsClient } from '../../shell/workspace/connectionsClient.js'
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { canStopAnswer, checkingEndOf, choicesOf, columnRows, costOf, initialState, isMine, needsCharge, viewOf,
  withCharge } from './requestState.js'
import { createOutbox, createWarm, followChat, formTap, newRequestId } from './requestStream.js'
import { ANSWER_STOP, answerStopLook, approvalLook, askLook, failedRowLook, outboxLooks, pressOf, rowLook } from './outgoing.js'
import { createChatsClient } from './chatsClient.js'
import { chatOutcome, isGone, restoreChat } from '../../lib/chatOutcome.js'
import { useLive } from '../../live/useLive.js'
import { oneRead, whenNextRunsOut } from '../../live/oneRead.js'
import { getWorkspaceId } from '../../lib/workspace.js'
import { useCheckingReply } from '../chat/useCheckingReply.js'
import { publishChatSignal, resetChatSignal, signalFromChat } from '../orb/chatSignal.js'
import { getActivity, setActivity } from '../activity.js'
import { useOpenItems, readDelivery, runsOut } from './useOpenItems.js'
import { openedFor, sentHere } from './openTabs.js'

const NO_OPTIONS = {}
const NO_ITEMS = Object.freeze({ live: [], ended: [] })
const NO_SUBSCRIBE = () => () => {}
// while New chat waits for its chat no chat is open: nothing of the one that was left is drawn, and nothing can go there
const BETWEEN = Object.freeze({ cid: null, leaving: true, historyReady: false, head: undefined, meter: undefined, state: initialState(),
  out: NO_ITEMS, rows: [], target: null, openItems: null, outboxRows: [], status: 'loading', checking: null, latestId: null,
  warm: { schedule() {}, cancel() {} }, oldChat: false, readOnly: false, sendable: 'wait', gone: null })
// a charge read while some of the request's charges are still open is read again, at most CHARGE_READS times in all
const CHARGE_READS = 3
const CHARGE_AGAIN_MS = 4000
const pause = (ms) => new Promise(resolve => setTimeout(resolve, ms))

/** The places that post on a request's row, each a look of `outgoing.js`: the ask, the stream's failed line,
 *  the work line's Stop, the plan card. `offered` is what the stream allows there; the look adds what this screen
 *  sent. */
export function placesOf(state, req, out, me) {
  const view = viewOf(state, req.id, { me, items: out.live, ended: out.ended })
  const options = choicesOf(state, req.id, { me })
  const work = req.workItemId ? state.work[req.workItemId] : null
  return {
    view, options,
    ask: options ? askLook(options.formId, state, out, options.tappable) : null,
    failed: failedRowLook(req, out, (view === 'failed' || req.answer?.kind === 'failed') && isMine(req, me) && !!req.message),
    answerStop: work ? null : answerStopLook(req.id, state, out, canStopAnswer(state, req.id, { me })),
  }
}

/** The decision line of an approval card (its item's look, else Approve and Reject while it is open). */
export const approvalPlace = (aid, state, out) => approvalLook(aid, state, out, true)

/** The look of a request's own item at its row, and the items drawn at their own outbox row. */
export { rowLook, outboxLooks }

// `delivery`: the outbox's timing and storage (tests only; the screen uses the defaults of requestStream.js)
export function useChatRuntime({ backend, delivery = NO_OPTIONS, me }) {
  const chats = useMemo(() => createChatsClient({ backend }), [backend])
  const [cid, setCid] = useState(null)
  // The host can create a chat before its composer mounts. Only a deliberate
  // New chat asks for focus, never an automatic resume or a history link.
  const focusChat = useRef(null)
  // New chat was pressed and its chat is not there yet; `made` is the chat that press made; the newest press counts
  const [leaving, setLeaving] = useState(false)
  const [made, setMade] = useState(null)
  const starting = useRef(null)
  const finding = useRef(null)                  // the look for the chat to open first, while it lasts
  const [target, setTarget] = useState(null)
  // the chat's head: undefined while it is read, then the head or null (none)
  const [head, setHead] = useState(undefined)
  // the outcome of opening a chat that cannot be opened (lib/chatOutcome.js: trashed or not_found), or null
  const [gone, setGone] = useState(null)
  const [opening, setOpening] = useState(0)      // one more try to find the chat to open first
  // the head the server's own answer brought with the chat (opened first, or just made), the one read of the open chat's,
  // and whether a chat changed while none was open yet: then the head that was brought may be the old one
  const headOf = useRef({ initial: null, read: null, changed: false })
  async function createChat() {
    const id = await chats.create()
    headOf.current.initial = { backend, thread: { id, can_write: true, has_messages: false } }
    return id
  }
  const [state, setStateRaw] = useState(initialState)
  const stateRef = useRef(state)
  const [status, setStatus] = useState('loading')
  const [newest, setNewest] = useState(null)
  // false while the chat is read again from zero after a fact was forgotten (requestStream.js onCurrent)
  const replaying = useRef(false)
  const [outbox, setOutbox] = useState(null)
  const out = useSyncExternalStore(outbox ? outbox.subscribe : NO_SUBSCRIBE, outbox ? outbox.snapshot : () => NO_ITEMS)
  const { pending: checking, latestId, start: startChecking, finish: finishChecking,
    clear: clearChecking, activeId: checkingId } = useCheckingReply()

  // The open chat's head is read when the chat opens, and again when the chat itself changed (its note: renamed, shared,
  // in the trash, summed up, words of it hidden), when lines of what waits came under an answer, and while it holds such
  // lines, when a card changed or one of them ran out. A message changes nothing of it.
  const refreshHead = () => {
    if (headOf.current.read) return headOf.current.read()
    headOf.current.changed = true
  }
  const plain = useRef({})                      // the messages this window sent without a picture, by their id
  const claims = useOpenItems({ backend, cid, me, state, checking, refresh: refreshHead })
  const lines = head?.id === cid ? head?.open_items : null
  const hasLines = !!lines && Object.keys(lines).length > 0
  useLive(['chats.chats'], refreshHead, undefined, cid)
  useLive(['actions.waiting', 'actions.done'], () => (hasLines ? refreshHead() : undefined))
  useEffect(() => whenNextRunsOut(runsOut(lines), refreshHead), [lines]) // eslint-disable-line react-hooks/exhaustive-deps

  // the chat to open first: the person's newest own chat, else a new chat on the runtime
  useEffect(() => {
    if (cid) return
    const controller = finding.current = new AbortController()
    const { signal } = controller
    headOf.current.changed = false
    ;(async () => {
      let thread
      try {
        thread = await chats.resume(signal)
      } catch (error) {
        if (!signal.aborted) { setGone({ state: 'failed', error }); setStatus('closed') }
        return
      }
      try {
        if (signal.aborted) return
        const id = thread?.id || await createChat()
        if (signal.aborted) return
        if (thread) headOf.current.initial = thread.context ? { thread, backend } : null
        setCid(id)
      } catch { if (!signal.aborted) setStatus('closed') }
    })()
    return () => controller.abort()
  }, [chats, opening, cid])

  // the chat's head (whose it is, how many saved messages it holds): a chat written before the runtime has saved
  // messages and no request in the stream; it is read in History, never drawn here as if it were live
  useEffect(() => {
    if (!cid) return undefined
    const controller = new AbortController()
    let known = false
    setHead(undefined)                  // another chat: its head is not known yet; a later read keeps what is shown
    setGone(null)
    const read = headOf.current.read = oneRead(async () => {
      const outcome = await chatOutcome(backend, cid, { compact: true, signal: controller.signal })
      if (controller.signal.aborted) return
      if (outcome.state === 'open') { setHead(outcome.head); setGone(null) }
      else if (isGone(outcome)) { setHead(null); setGone(outcome) }
      else if (!known) setGone(outcome)                      // a failed refresh keeps an open chat
      known ||= outcome.state === 'open' || isGone(outcome)
      return outcome.state === 'open' || isGone(outcome)
    }, { wanted: () => !controller.signal.aborted })
    const start = headOf.current.initial
    headOf.current.initial = null
    if (start?.backend === backend && start.thread.id === cid && !headOf.current.changed) {
      known = true
      setHead(start.thread)
    } else read()
    return () => { controller.abort(); headOf.current.read = null }
  }, [backend, cid])
  // The outcome already carries the meter.
  const latestMeasured = state.order.findLast(id => state.requests[id]?.routing?.context?.used_tokens)
  const measured = state.requests[latestMeasured]?.routing?.context
  const meter = measured ? { ...head?.context, used_tokens: measured.used_tokens,
    budget_tokens: measured.budget_tokens, percent: measured.percent } : head?.context

  useEffect(() => {
    if (!cid) return undefined
    const fresh = initialState()
    setNewest(null)
    stateRef.current = fresh
    setStateRaw(fresh)
    setLeaving(false)          // with the old chat's rows gone, never a frame before
    const box = createOutbox({ ...delivery, backend, cid, business: getWorkspaceId() })
    setOutbox(box)
    box.observe(fresh)
    const setState = (next) => {
      const id = checkingId()
      const req = id && next.requests[id]
      if (req) {
        const end = checkingEndOf(next, id)
        if (end === 'stopped') finishChecking(id)
        else if (end === 'words') finishChecking(id, true)
        else if (end === 'ended') finishChecking(id)
      }
      stateRef.current = next
      setStateRaw(next)
    }
    const stop = followChat({ backend, cid, sleep: delivery.sleep, getState: () => stateRef.current, setState, onStatus: (s) => setStatus(s),
      onReady: (n) => setNewest(n), onCurrent: (now) => { replaying.current = !now; if (!now) refreshHead() } })
    return () => { stop(); box.stop() }
  }, [backend, cid, delivery, checkingId, finishChecking])

  // the stream is read as facts after every step (a fact read again changes nothing)
  useEffect(() => { if (outbox) outbox.observe(state) }, [state, outbox])

  // The cost shown about a request is the settled ledger total of the whole request.
  // The stream's own mark (`request.charged`) is written when the conversation ends, before a work it started runs, so
  // once a work answered the runtime reads the same one read for it (GET /brain/v2/requests/{rid}/charge: services/
  // registry/look.py charge, the registry's costs.charges, services/usage/ledger.py request_cost), once per request in
  // this chat; again briefly while open or estimated. Until it is read the mark says not settled yet.
  const charges = useRef({ cid: null, asked: {} })
  useEffect(() => {
    if (!cid) return
    if (charges.current.cid !== cid) charges.current = { cid, asked: {} }
    const mine = charges.current
    for (const rid of state.order) {
      if (mine.asked[rid] || !needsCharge(state.requests[rid])) continue
      mine.asked[rid] = true
      const read = (left) => {
        const again = () => {
          if (left > 1 && charges.current === mine) (delivery.sleep || pause)(CHARGE_AGAIN_MS).then(() => read(left - 1))
        }
        Promise.resolve().then(() => backend.json(`/brain/v2/requests/${encodeURIComponent(rid)}/charge`)).then((body) => {
          if (charges.current !== mine) return
          const next = withCharge(stateRef.current, rid, body)
          stateRef.current = next
          setStateRaw(next)
          const charge = costOf(next.requests[rid])
          if (charge?.open || charge?.about) again()
        }, again)
      }
      read(CHARGE_READS)
    }
  }, [state, cid, backend, delivery])
  useEffect(() => {
    if (!checking) return
    const item = rowLook(checking.id, state, out) || outboxLooks(state, out).find(look => look.of.id === checking.id)
    if ((!item && !state.requests[checking.id]) || ['noReply', 'usageUnavailable', 'notSent'].includes(item?.line)) {
      finishChecking(checking.id)
    }
  }, [checking, state, out, finishChecking])

  // the orb's chat signal, and the activity: thinking while words are written or work is read, idle after
  const signal = useMemo(() => signalFromChat(state, { me }), [state, me])
  useEffect(() => {
    if (cid) publishChatSignal(signal)
    return () => resetChatSignal()
  }, [signal, cid])
  const busy = !!checking || signal.writing || signal.reading
  useEffect(() => {
    const now = getActivity().state
    if (busy && now === 'idle') setActivity({ state: 'thinking' })
    if (!busy && now === 'thinking') setActivity({ state: 'idle' })
  }, [busy])

  const rows = useMemo(() => columnRows(state), [state])
  const outboxRows = outboxLooks(state, out)
  const warm = useMemo(() => createWarm({ backend, cid, now: delivery.now }), [backend, cid, delivery.now])
  useEffect(() => () => warm.cancel(), [warm])
  // the stream's first frame says the runtime holds nothing of this chat while its head counts saved messages
  const oldChat = !!head && (head.has_messages || Number(head.message_count) > 0) && newest === 0 && !rows.length && !outboxRows.length
  const readOnly = !!head && head.can_write === false
  // THE one readiness of the composer and of `actions.send`: 'no' (the chat cannot take words: the stream refused
  // it, an old chat, another person's), 'wait' (not known yet: the chat is being opened, its head read, its stream's
  // first frame not in; a press is held and goes out once it is 'yes'), 'yes'. The screen reads only this value.
  const known = !!outbox && head !== undefined && (newest !== null || status === 'reconnecting')
  const sendable = leaving ? 'wait' : status === 'closed' || oldChat || readOnly || gone ? 'no' : known ? 'yes' : 'wait'

  // every press reads its place's look again, from the outbox's view now
  const placesNow = (rid) => {
    const current = stateRef.current
    return outbox && current.requests[rid] ? { current, ...placesOf(current, current.requests[rid], outbox.snapshot(), me) } : null
  }
  // a press as its place's look says: the same failed item again, or a new item (it replaces a failed decision)
  const carry = (press, fields) => {
    if (!press || !outbox) return
    if (press.resend) { outbox.resend(press.resend); return }
    if (press.replace) outbox.discard(press.replace)
    const { message, ...extra } = fields()
    outbox.send(message, { ...extra, again: press.again })
  }
  // what such a press asks to open opens in this page
  const fromHere = (fields) => { sentHere(fields.id); return fields }
  const actions = {
    reconnect: (id) => createConnectionsClient({ backend }).reconnect(id),
    /** A message from the composer: `freeMs` is how long the composer was busy before it took the words. Sent only
     *  when `sendable` is 'yes'; otherwise false and the caller keeps the words (the composer holds its press).
     *  `opened`: the address and the tab this very press opened for a message that is only "open youtube" (openTabs.js). */
    send(words, freeMs = 0, { pictures = [], askReply, confirmation, regenerate, opened } = {}) {
      const text = String(words || '').trim()
      if (!text || sendable !== 'yes') return false
      // A second press (including the other choice) cannot start a second decision.
      if (confirmation && outbox.snapshot().live.some(item =>
        item.values?.confirmation?.question === confirmation.question)) return false
      warm.cancel()
      const id = newRequestId()
      startChecking(id)
      claims.watch(id)
      if (!pictures.length) plain.current[id] = true
      if (opened) openedFor(id, opened.tab)
      else sentHere(id)
      outbox.send(text, { id, values: opened ? { opened } : regenerate ? { regenerate } : confirmation ? { confirmation } : askReply && { askReply }, freeMs: Math.min(60000, Math.max(0, Math.floor(freeMs))), pictures })
      return true
    },
    // a tap is an outgoing item of kind tap: one id per form while its item lives; a removed tap's id is gone
    tap(rid, index) {
      const at = placesNow(rid)
      const option = at?.options?.options[index]
      if (!option) return
      carry(pressOf(at.ask, 'choices'), () => fromHere(formTap({ formId: at.options.formId, ...option }, outbox.snapshot().live)))
    },
    // the stream's failed line: a NEW request of origin retry, at most one live per failed request
    retry(req) {
      const at = placesNow(req.id)
      carry(pressOf(at?.failed, 'retryRequest'),
        () => fromHere({ message: req.message, id: newRequestId(), kind: 'retry', target: req.id, origin: 'retry', originRef: req.id }))
    },
    resend(id) {
      if (id === latestId) clearChecking()
      outbox?.resend(id)
    },
    discard(id) { finishChecking(id); outbox?.discard(id) },
    // Stop: an outgoing item of kind stop (id stop:<wid>, its own lane, stored); a failed one is sent again
    stop(rid) {
      const at = placesNow(rid)
      const press = pressOf(at?.answerStop, 'stop')
      if (press) finishChecking(rid)
      carry(press, () => ({ message: '', id: `stop:${ANSWER_STOP}${rid}`, kind: 'stop', target: `${ANSWER_STOP}${rid}` }))
    },
    // a decision on an approval: an outgoing item of kind decide (a click id; a new one once failed)
    // `always`: approve this card and always allow its kind of action, in the same call
    decide(aid, approve, always = false) {
      if (!outbox) return
      carry(pressOf(approvalLook(aid, stateRef.current, outbox.snapshot(), true), approve ? 'approve' : 'reject'),
        () => ({ message: '', id: newRequestId(), kind: 'decide', target: aid, approve, ...(always && approve ? { always: true } : {}) }))
    },
    /** A new chat on the runtime: the transcript empties and the new chat is the open one. */
    async newChat() {
      if (leaving) return true
      clearChecking()
      setTarget(null)
      setMade(null)
      setLeaving(true)
      // the person wants a new chat: the one still looked for would open first and take the words typed for the new one
      finding.current?.abort()
      const mine = starting.current = {}
      try {
        const id = await createChat()
        if (starting.current !== mine) return true          // another chat was opened meanwhile: it stays open
        focusChat.current = id
        setMade(id)
        setCid(id)
        return true
      } catch {
        if (starting.current !== mine) return true
        setLeaving(false)
        if (!cid) setOpening(n => n + 1)                      // no new chat and none open: the last one is looked for again
        return false
      }
    },
    refreshHead,
    retryOpen() {
      setGone(null)
      if (cid) { refreshHead(); return }
      setStatus('loading')
      setOpening(n => n + 1)
    },
    async dismissReminder(rid) {
      await readDelivery(backend, cid, rid, 'dismiss')
      refreshHead()
    },
    openChat(id, requestId, from) {
      if (!id) return
      setTarget(requestId ? { cid: id, rid: requestId, from } : null)
      starting.current = null
      if (id !== cid) { clearChecking(); setCid(id) }
      else setLeaving(false)
    },
    /** The open chat, which is in my trash, back in the list (the line's Restore). */
    async restoreOpen() {
      const ok = await restoreChat(backend, cid)
      if (ok) refreshHead()
      return ok
    },
  }
  const isCurrent = () => !cid || (status === 'live' && !replaying.current)
  const open = { cid, made, leaving, focusChat, isCurrent, historyReady: newest !== null && state.cursor >= newest, head, meter, chats, state, out, rows, target, openItems: lines, outboxRows, status, checking, latestId, warm, oldChat, readOnly, sendable, gone, actions, me, plain }
  return leaving ? { ...open, ...BETWEEN } : open
}
