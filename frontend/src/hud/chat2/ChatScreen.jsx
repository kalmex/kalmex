// THE CHAT SCREEN (chat screen slice 1, DESIGN 4.1): the approved chat design (the transparent transcript between the
// lamp and the docked orb, Kalmex's name dot and words, the person's lines on the far side,
// the drag overlay and the composer under it), fed only by the agent runtime: its rows come from one hook,
// useChatRuntime.js (the stream's state and the outbox), and are drawn by hud/chat2/rows. The same screen on the
// computer (HudScreen) and on the phone (PhoneChat, `phone`). There is one conversation path and no switch.
//
// The screen keeps UI state only: the draft, the attached text files, the opened result, the drag
// overlay. What a person is doing (the draft, the attached files, the opened result, the place read in the transcript)
// lives in the chat's one store outside both layouts (chatKeep.js, S28 - CHAT-PANEL-NARROW fix 2), so the switch between
// the HUD and the phone page keeps it. Controls are drawn only when something reads them: attach, the quick
// select (QuickSelect.jsx: this chat's model, read by the one setting's reader on every request, S10 -
// MODEL-SELECTOR-M4), send, close; the camera and the folder are not drawn until they have a live reader.
import { Refusal } from '../../shell/ui/refusal.jsx'
import { canRetryRead } from '../../shell/backend/readJson.js'
import { refusal, refusalOf } from '../../shell/backend/refusal.js'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, Button, Hint, IconButton, SideScroll } from '@kalmex/ui/react'
import { useKitFrames } from '../../lib/kit.js'
import { getWorkspacePerson, getWorkspaceId } from '../../lib/workspace.js'
import { formatsFor } from '../../shell/i18n/format.js'
import { c, a, ah } from '../tokens.js'
import { CheckingAnnouncement } from '../chat/CheckingLine.jsx'
import { ChatOutcome } from '../../components/ChatOutcome.jsx'
import { usePlaces } from '../../shell/places/Places.jsx'
import '../chat/chat.css'
import { useChatRuntime } from './useChatRuntime.js'
import { readyModel, useResumeWaiting } from './aiResume.js'
import { RepairContext, useRepairs } from './repairs.js'
import { openTab, useSites } from './openTabs.js'
import { useGo } from './rows/OpenThis.jsx'
import { isMine, lastModelNote } from './requestState.js'
import { TaskCalendar } from './TaskCalendar.jsx'
import { againIn, calendarIn } from '../../lib/connectFromChat.js'
import { useChatDraftScope, useKept } from './chatKeep.js'
import { FactMark } from '../../shell/workspace/FactReview.jsx'
import { RequestRow, UnconfirmedRow } from './rows/RequestRow.jsx'
import { StatusLine } from './rows/StatusLine.jsx'
import { RequestProvider, RequestPanel } from './RequestPanel.jsx'
import { Beside } from './Beside.jsx'
import { ResultView } from './rows/OpenRows.jsx'
import { QuickSelect } from './QuickSelect.jsx'
import { ConversationMeter } from './ConversationMeter.jsx'
import { ComposerPicture } from './PictureViews.jsx'
import { PICTURE_MAX, discardPicture, isPictureFile, shrink, uploadPicture, useKeptPictures, useSentPictures } from './pictures.js'
import { createModelsClient } from '../../shell/workspace/modelsClient.js'
import { insteadOf, kindOf, ownModel as ownModelOf, rowOf } from '../../shell/workspace/modelChoice.js'
import { useModelView } from './QuickSelect.jsx'

const ACCENT = 'cyan'
const MAX_MESSAGE = 32000          // the runtime's cap of one message (its send route's NewRequest)
const TEXT_EXTENSIONS = ['txt', 'md', 'py', 'js', 'jsx', 'ts', 'tsx', 'json', 'csv', 'html', 'css', 'scss', 'yaml', 'yml', 'xml', 'sh', 'bat',
  'ps1', 'c', 'cpp', 'h', 'hpp', 'java', 'rs', 'go', 'rb', 'php', 'sql', 'toml', 'ini', 'cfg', 'conf', 'log', 'r', 'swift', 'kt', 'dart']
const NO_OPTIONS = {}
const FADE_TOP = `linear-gradient(to bottom, transparent 0, ${c(ACCENT)} 24px)`
const FADE_BOTH = `linear-gradient(to bottom, transparent 0, ${c(ACCENT)} 24px, ${c(ACCENT)} calc(100% - 24px), transparent 100%)`

function fileCategory(file) {
  if (file.type.startsWith('image/')) return 'image'
  if (file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf')) return 'pdf'
  const ext = file.name.split('.').pop().toLowerCase()
  return TEXT_EXTENSIONS.includes(ext) ? 'text' : 'binary'
}

// Only a late answer needs an observer. The receipt identifies that answer for this reader and
// business without storing the contents. Another tab can dismiss the same notice while it is open.
function LateNotice({ receipt, id, children }) {
  const key = 'kalmex.result.seen.' + receipt
  const read = () => {
    try { return localStorage.getItem(key) === '1' } catch { return false }
  }
  const [seen, setSeen] = useState(read)
  useEffect(() => {
    if (seen || typeof window === 'undefined' || typeof IntersectionObserver !== 'function') return
    const answer = document.getElementById(`chat2-request-${id}`)?.querySelector('[data-testid="chat2-answer"]')
    if (!answer) return
    const log = answer.closest('[data-hud="transcript"]')
    let frame
    const observer = new IntersectionObserver(entries => {
      cancelAnimationFrame(frame)
      if (document.hidden || !entries.at(-1)?.isIntersecting) return
      // A replay lays out at the top before restoring the reader's scroll position.
      // Count the answer only if it is still in the readable area after that paint.
      frame = requestAnimationFrame(() => {
        const box = answer.getBoundingClientRect()
        const area = log.getBoundingClientRect()
        if (document.hidden || !box.height || box.bottom <= area.top + 24 || box.top >= area.bottom - 24) return
        try { localStorage.setItem(key, '1') } catch { /* storage unavailable: dismiss in this tab */ }
        setSeen(true)
      })
    }, { root: log, rootMargin: '-24px 0px' })
    const watch = () => {
      observer.disconnect()
      if (read()) setSeen(true)
      else if (!document.hidden) observer.observe(answer)
    }
    const sync = e => { if (e.key === key && e.newValue === '1') setSeen(true) }
    window.addEventListener('storage', sync)
    document.addEventListener('visibilitychange', watch)
    watch()
    return () => {
      observer.disconnect()
      cancelAnimationFrame(frame)
      window.removeEventListener('storage', sync)
      document.removeEventListener('visibilitychange', watch)
    }
  }, [key, id, seen])
  return seen ? null : <li>{children}</li>
}

// Closing the chat is the host's control (the computer's header corner, HudCorner); `onClose` here is only Escape.
export function ChatScreen({ runtime: rt, backend, onClose, onHistory, onModels, onWork, phone = false, onConnections = null, orbRight = false, visible = true,
  formats: given, workspaceRole, settingsWindow, connectionView, flowOn = false, onFlowClose }) {
  const { t, i18n } = useTranslation()
  const { open: openPlace } = usePlaces()
  useChatDraftScope(rt.cid, rt.leaving)
  const [draft, setDraftRaw] = useKept('draft', '')
  const sentPictures = useSentPictures(backend, rt)
  const [pics, setPics] = useKept('pictures:' + rt.cid, [])      // { key, id, name, state: 'uploading' | 'confirm' | 'ready', preview }
  const uploads = useRef({})                      // key -> the AbortController of an upload still running
  const formats = useMemo(() => given || formatsFor({ language: i18n?.language }), [given, i18n?.language])
  const kitFrames = useKitFrames()
  const ai = useResumeWaiting({ backend, workspaceId: getWorkspaceId(), cid: rt.cid, state: rt.state, me: rt.me })
  const cloudKey = !!(ai && (ai.providers || []).some((p) => p.provider !== 'local' && (p.state === 'works' || p.state === 'not_tried')))
  const [problem, setProblem] = useState(null)
  const modelsClient = useMemo(() => createModelsClient({ backend }), [backend])
  // the chat's one read of the model setting, again when the menu opens and after an answer another model gave
  const [modelReads, setModelReads] = useState(0)
  const modelView = useModelView(modelsClient, rt.cid, [modelReads, pics.length, lastModelNote(rt.state, rt.me)].join())
  // the chosen model can not be used: which one answers, and the one press that makes it the choice from now on
  const ownModel = !!ownModelOf(modelView, ai)
  const instead = useMemo(() => {
    const other = ownModel ? null : insteadOf(modelView)
    return other && { ...other, save: () => modelsClient.pick(other.level, 'conversation', other.model, rt.cid) }
  }, [modelView, ownModel, modelsClient, rt.cid])
  const ready = ownModel ? null : readyModel(modelView, ai)
  // the chat's model cannot see pictures (the model view's own flag): said before sending, with the button that changes it
  const noSight = !!(modelView && rowOf(modelView, (kindOf(modelView, 'conversation') || {}).resolved?.model)?.image_input === false)
  const [dragging, setDragging] = useState(false)
  const [opened, setOpened] = useKept('opened', null)
  const dragDepth = useRef(0)
  const inputRef = useRef(null)
  const filesRef = useRef(null)
  const logRef = useRef(null)
  // The kit observes additions itself. A new ref on each keystroke would
  // detach and frame the entire transcript all over again.
  const transcript = useCallback(node => {
    logRef.current = node
    kitFrames(node)
  }, [kitFrames])
  const { rows, outboxRows, checking, latestId, status, oldChat, readOnly, sendable, gone } = rt
  // the composer takes words whenever the runtime's one readiness value is not 'no'; a Send pressed while it is
  // 'wait' is held here (the words stay in the box) and goes out once, when it turns 'yes' (C1). The hold carries what
  // was pressed: the message as it was then and the chat it was pressed in (S18 lows, item 1)
  const canSend = sendable !== 'no'
  const repairs = useRepairs({ rt, backend, workspaceRole, settingsWindow, cloudKey, ai, connectionView })
  const aloneOf = useSites(backend, settingsWindow === 'connections')
  const repeat = useCallback(explicit => {
    if (sendable !== 'yes' || !rt.cid || status !== 'live') return
    if (!explicit && !rt.historyReady) return
    const rid = againIn(rt.cid, rt.state.requests, explicit)
    const asked = rid && rt.state.requests[rid]
    if (asked && isMine(asked, rt.me)) rt.actions.send(asked.message)
  }, [rt, sendable, status])
  // back from connecting an account for this chat's last request: it is sent again once, while nothing came after it
  useEffect(() => { repeat() }, [repeat])
  useLayoutEffect(() => {
    if (rt.cid && rt.focusChat?.current === rt.cid && canSend && inputRef.current) {
      inputRef.current.focus({ preventScroll: true })
      rt.focusChat.current = null
    }
  }, [rt.cid, rt.focusChat, canSend])
  const [held, setHeld] = useState(null)
  const [fadeEnd, setFadeEnd] = useState(false)       // the transcript is read above its end: its bottom edge fades too
  const fadeNow = useRef(false)
  // the bottom fade follows what is drawn in the same frame as the change that needs it, and only when it changes
  const fadeTo = (el, on) => {
    if (fadeNow.current === on) return
    fadeNow.current = on
    // the mask is written on the element in this frame (no redraw of the screen), React keeps the same value for its next draw
    el.style.maskImage = el.style.WebkitMaskImage = on ? FADE_BOTH : FADE_TOP
    setFadeEnd(on)
  }
  const jumped = useRef(null)
  const hasRows = rows.length > 0 || outboxRows.length > 0 || oldChat || !!gone

  useKeptPictures(backend, rt.cid, pics, setPics)       // a ready picture outlives a reload (pictures.js)

  // the text box is as tall as the words in it (also words kept across a layout switch), up to 120px, and never taller
  // than the room the panel has left once the answer shows the kit's readable minimum (--k-read-min, or all of it when it
  // is shorter) and the panel stays on the screen: in every layout, on the HUD and the phone page alike. More lines
  // scroll inside the box.
  useLayoutEffect(() => {
    const box = inputRef.current
    if (!box?.style || typeof getComputedStyle !== 'function') return undefined
    let sizes = ''
    const fit = () => {
      box.style.height = 'auto'
      const one = box.offsetHeight                                    // one line (rows=1)
      box.style.height = Math.max(one, Math.min(box.scrollHeight, 120)) + 'px'
      const log = logRef.current
      const panel = box.closest('[data-hud="chat-panel"]')
      // A classic scrollbar takes space inside the log. Match the actual answer edge.
      panel?.style.setProperty('--chat-scrollbar', (log ? log.offsetWidth - log.clientWidth : 0) + 'px')
      let over = 0
      if (log?.isConnected) {
        const read = parseFloat(getComputedStyle(log).getPropertyValue('--k-read-min')) || 120
        over = Math.max(over, Math.min(read, log.scrollHeight) - log.clientHeight)
      }
      if (panel) over = Math.max(over, -panel.getBoundingClientRect().top)
      if (over > 0.5) box.style.height = Math.max(one, box.offsetHeight - Math.ceil(over)) + 'px'
      sizes = `${box.clientWidth} ${log?.clientHeight ?? 0} ${log?.scrollHeight ?? 0} ${window.innerHeight}`
    }
    fit()
    // a new width wraps the words again, a new height gives the panel new room (a layout switch, a resized window), a
    // longer answer asks for its readable minimum
    const again = () => { const log = logRef.current; if (`${box.clientWidth} ${log?.clientHeight ?? 0} ${log?.scrollHeight ?? 0} ${window.innerHeight}` !== sizes) fit() }
    const watch = typeof ResizeObserver === 'function' ? new ResizeObserver(again) : null
    if (watch) {
      watch.observe(box)
      if (logRef.current) watch.observe(logRef.current)
      const column = logRef.current?.querySelector('[data-testid="chat2-column"]')
      if (column) watch.observe(column)
    }
    window.addEventListener('resize', again)
    return () => { watch?.disconnect(); window.removeEventListener('resize', again) }
  }, [draft, phone, hasRows])

  // the place read in the transcript, in the chat's store (chatKeep.js): the chat, the request at the view's top edge and
  // how far into it (a share of its height, so the other layout, with other line breaks, opens on the same lines), or
  // the newest line. A screen drawn while a place above the newest line is kept goes back to it once that request is
  // drawn again.
  const [place, setPlace] = useKept('place', null)
  const restoring = useRef(place && !place.newest ? place : null)
  const kept = useRef(place)
  kept.current = place
  const keep = (at) => { kept.current = at; setPlace(at) }
  // the place in this chat above its newest line that the person reads; without one the chat stays at its newest line
  const readAbove = () => (kept.current?.cid === rt.cid && !kept.current.newest ? kept.current : null)
  // when the person last moved the transcript (a wheel, a touch, a press on it or its scrollbar, a key, the focus moved into
  // it): only a scroll of theirs moves the place read; one the browser makes (a size change, a layout switch, a transcript
  // that cannot scroll that far in this layout) takes the kept place again instead
  const personAt = useRef(-Infinity)
  const pressed = useRef(false)                        // a press on the transcript or its scrollbar is held
  const felt = () => { personAt.current = typeof performance !== 'undefined' ? performance.now() : Date.now() }
  const theirs = () => pressed.current || (typeof performance !== 'undefined' ? performance.now() : Date.now()) - personAt.current < 1000
  useEffect(() => {
    const timer = setTimeout(() => { restoring.current = null }, 4000)   // a request that is no longer drawn: the newest line
    return () => clearTimeout(timer)
  }, [])

  // goes back to the kept place: true once it is taken; false while its request, or the lines under it that let the
  // transcript scroll that far, are not drawn yet
  const goBack = (el) => {
    const back = restoring.current
    const row = typeof document !== 'undefined' ? document.getElementById(`chat2-request-${back.id}`) : null
    if (!row || !el.contains(row)) return false
    const r = row.getBoundingClientRect()
    const want = el.scrollTop + r.top + back.into * r.height - el.getBoundingClientRect().top
    el.scrollTop = want
    fadeNow.current = el.scrollHeight - el.scrollTop - el.clientHeight > 4   // kept in step with what fadeTo compares
    setFadeEnd(fadeNow.current)
    return el.scrollTop >= want - 1
  }
  // takes the kept place again on every frame until it holds (its request and the lines under it laid out), for about
  // two seconds at most; returns its stop
  const takeBack = (el) => {
    let frame = 0
    let tries = 0
    const again = () => {
      if (!restoring.current) return
      if (goBack(el) || ++tries > 120) {
        // the place is taken (or the transcript scrolls no further in this layout): it stays the place read until the
        // person scrolls
        restoring.current = null
      } else frame = requestAnimationFrame(again)
    }
    again()
    return () => cancelAnimationFrame(frame)
  }

  // auto-scroll to the newest line, never while the person holds a selection in the transcript or reads above
  useEffect(() => {
    const el = logRef.current
    if (!el) return undefined
    const target = rt.target
    if (target && target.cid === rt.cid && jumped.current !== target &&
        document.getElementById(`chat2-request-${target.rid}`)) {
      jumped.current = target
      const place = { cid: rt.cid, id: target.rid, newest: false, into: 0 }
      restoring.current = place
      keep(place)
    }
    const back = restoring.current
    if (back) {
      if (back.cid !== rt.cid) {
        if (!rt.cid) return undefined                      // the chat is still being opened
        restoring.current = null                           // another chat: its newest line
      } else {
        return takeBack(el)
      }
    }
    if (readAbove()) return undefined
    const sel = typeof window !== 'undefined' && window.getSelection ? window.getSelection() : null
    if (sel && !sel.isCollapsed && el.contains(sel.anchorNode)) return undefined
    el.scrollTop = el.scrollHeight
    return undefined
  }, [rows, outboxRows, checking, rt.cid, rt.target])
  useEffect(() => {
    const el = logRef.current
    if (!el || !el.addEventListener) return undefined
    let stop = () => {}
    // the transcript or its column changed size (the window resized within one layout, an answer above grew): its lines
    // wrap anew, so it goes back to the place read instead of keeping a pixel offset that now shows other lines
    const again = () => {
      const below = () => el.scrollHeight - el.scrollTop - el.clientHeight
      const now = readAbove()
      // the newest line stays in view; the fade is judged after that, or it would show for one frame at every new line
      if (!restoring.current && !now && below() > 1) el.scrollTop = el.scrollHeight
      fadeTo(el, below() > 4)
      if (restoring.current || !now) return
      restoring.current = now
      stop = takeBack(el)
    }
    const onScroll = () => {
      const below = el.scrollHeight - el.scrollTop - el.clientHeight
      // a line scrolled under the bottom edge fades out instead of being cut in half; at the end nothing fades
      fadeTo(el, below > 4)
      if (restoring.current) return                        // the kept place is not taken yet: keep it
      // a scroll the page or the browser made, not the person: the place read (or the newest line) is taken again. The
      // browser reports a scroll a moment late: lines that arrived meanwhile do not mean the person went up
      if (!theirs()) { again(); return }
      // the request at the view's top edge, and how far into it
      const top = el.getBoundingClientRect().top
      const at = [...el.querySelectorAll('[data-testid="chat2-request"][id^="chat2-request-"]')].find(n => n.getBoundingClientRect().bottom > top + 1)
      const r = at ? at.getBoundingClientRect() : null
      keep(below <= 60 || !r ? { cid: rt.cid, newest: true }
        : { cid: rt.cid, newest: false, id: at.id.slice('chat2-request-'.length), into: r.height ? (top - r.top) / r.height : 0 })
    }
    el.addEventListener('scroll', onScroll)
    const moves = ['wheel', 'touchstart', 'touchmove', 'pointerdown', 'keydown', 'focusin']   // focusin: the keyboard's focus scrolls a part into view
    for (const type of moves) el.addEventListener(type, felt, { passive: true })
    // a held press moves the transcript for as long as it is held (its scrollbar, a selection drawn past its edge)
    const press = () => { pressed.current = true }
    const release = (e) => {
      if (!pressed.current || (e.type === 'pointermove' && e.buttons)) return
      pressed.current = false
      felt()
    }
    const ends = ['pointerup', 'pointercancel', 'pointermove']   // a move with no button down: the release was not reported
    el.addEventListener('pointerdown', press, { passive: true })
    for (const type of ends) window.addEventListener(type, release, { passive: true })
    const watch = typeof ResizeObserver === 'function' ? new ResizeObserver(again) : null
    if (watch) {
      watch.observe(el)
      const column = el.querySelector('[data-testid="chat2-column"]')
      if (column) watch.observe(column)
    }
    return () => {
      el.removeEventListener('scroll', onScroll)
      for (const type of moves) el.removeEventListener(type, felt)
      el.removeEventListener('pointerdown', press)
      for (const type of ends) window.removeEventListener(type, release)
      pressed.current = false
      if (watch) watch.disconnect()
      stop()
    }
  }, [hasRows, rt.cid]) // eslint-disable-line react-hooks/exhaustive-deps

  // the mouse wheel anywhere outside another scroller scrolls the transcript
  useEffect(() => {
    if (typeof window === 'undefined' || !window.addEventListener) return undefined
    const onWheel = (e) => {
      const el = logRef.current
      if (!el || el.contains(e.target)) return
      for (let n = e.target; n && n !== document.body; n = n.parentElement) {
        if (n.scrollHeight > n.clientHeight + 4 && ['auto', 'scroll'].includes(getComputedStyle(n).overflowY)) return
      }
      if (e.target?.closest?.('input, textarea, select')) return
      felt()
      el.scrollTop += e.deltaY
    }
    window.addEventListener('wheel', onWheel, { passive: true })
    return () => window.removeEventListener('wheel', onWheel)
  }, [])

  // a picture is made smaller in the browser, then stored by the server once (pictures.js); the preview shows at once
  const takePictures = (list) => {
    setProblem(null)
    const room = PICTURE_MAX - pics.length
    if (list.length > room) setProblem(refusal(t, 'refusal.code.picture_limit'))
    for (const file of list.slice(0, Math.max(0, room))) {
      const key = `${Date.now()}-${Math.random().toString(36).slice(2)}`
      const controller = new AbortController()
      const documentFile = !isPictureFile(file)
      const patch = (change) => setPics(prev => prev.map(p => (p.key === key ? { ...p, ...change } : p)))
      setPics(prev => [...prev, { key, id: null, name: file.name || 'picture', state: 'uploading', mime: file.type,
        ...(fileCategory(file) === 'text' ? { size: file.size } : {}), preview: documentFile ? null : URL.createObjectURL(file) }])
      const upload = async (confirmed) => {
        const { blob, name } = documentFile ? { blob: file, name: file.name } : await shrink(file)
        if (!rt.cid) throw Object.assign(new Error('chat'), { code: 'picture_failed' })
        const got = await uploadPicture(backend, rt.cid, blob, name, controller.signal, confirmed)
        if (got.ask) {
          patch({ state: 'confirm', page_count: got.ask, confirm: () => {
            patch({ state: 'uploading', confirm: null })
            void start(true)
          } })
          return
        }
        if (got.code === 'aborted') return
        if (!got.ok) throw Object.assign(new Error(got.code), { code: got.code })
        if (controller.signal.aborted) { void discardPicture(backend, rt.cid, got.picture.id); return }
        setPics(prev => {
          // the same picture twice is one stored picture: the second preview is dropped
          if (prev.some(p => p.key !== key && p.id === got.picture.id)) return prev.filter(p => p.key !== key)
          return prev.map(p => (p.key === key ? { ...p, ...got.picture, state: 'ready' } : p))
        })
      }
      function start(confirmed) {
        uploads.current[key] = controller
        return upload(confirmed).catch(error => {
          if (controller.signal.aborted) return
          setPics(prev => prev.filter(p => p.key !== key))
          setProblem(refusalOf(t, error, 'refusal.code.picture_failed', { codes: { type: 'refusal.code.picture_type' } }))
        }).finally(() => delete uploads.current[key])
      }
      void start(false)
    }
  }
  const removePicture = (item) => {
    uploads.current[item.key]?.abort()
    setPics(prev => prev.filter(p => p.key !== item.key))
    if (item.id && rt.cid) void discardPicture(backend, rt.cid, item.id)
  }

  async function takeFiles(list) {
    if (!list.length) return
    const pictures = list.filter(f => isPictureFile(f) || fileCategory(f) !== 'binary')
    if (pictures.length) takePictures(pictures)
    if (pictures.length !== list.length) setProblem(refusal(t, 'refusal.code.picture_type'))
  }

  // drag and drop anywhere on the page
  useEffect(() => {
    if (!visible || typeof window === 'undefined' || !window.addEventListener) return undefined
    const enter = (e) => { if (!e.dataTransfer?.types?.includes('Files')) return; dragDepth.current += 1; setDragging(true) }
    const leave = () => { dragDepth.current -= 1; if (dragDepth.current <= 0) { dragDepth.current = 0; setDragging(false) } }
    const over = (e) => e.preventDefault()
    const drop = (e) => { e.preventDefault(); dragDepth.current = 0; setDragging(false); void takeFiles(Array.from(e.dataTransfer?.files || [])) }
    window.addEventListener('dragenter', enter)
    window.addEventListener('dragleave', leave)
    window.addEventListener('dragover', over)
    window.addEventListener('drop', drop)
    return () => {
      window.removeEventListener('dragenter', enter)
      window.removeEventListener('dragleave', leave)
      window.removeEventListener('dragover', over)
      window.removeEventListener('drop', drop)
    }
  }, [visible, rt.cid, pics.length]) // eslint-disable-line react-hooks/exhaustive-deps

  // typing anywhere focuses the composer; Escape closes the chat
  useEffect(() => {
    if (!visible || typeof window === 'undefined' || !window.addEventListener) return undefined
    const onKey = (e) => {
      if (e.key === 'Escape') { if (!e.defaultPrevented && !document.querySelector('[role="dialog"]')) onClose?.(); return }
      if (e.metaKey || e.ctrlKey || e.altKey) return
      const tag = document.activeElement?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'BUTTON') return
      if (e.key.length === 1) inputRef.current?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [visible, onClose])

  const setDraft = (value) => {
    if (!draft && value && ai?.local) rt.warm.schedule()
    setDraftRaw(value)
  }
  const send = (stamp) => {
    const start = performance.now()
    const at = Number.isFinite(stamp) && stamp >= 0 && stamp <= start ? stamp : start
    const waiting = pics.some(p => p.state === 'uploading')
    const sending = pics.filter(p => p.state === 'ready')
    if (waiting) { setProblem(refusal(t, 'hud.chat.pictureWait')); return }
    if (pics.some(p => p.state !== 'ready')) return
    // a picture alone, without words, can be sent: the message then holds one plain word of its own
    const message = draft.trim() || (sending.some(p => p.size != null) ? t('hud.chat.fileOnly')
      : sending.some(p => p.page_count) ? t('hud.chat.pdfOnly') : sending.length ? t('hud.chat.pictureOnly') : '')
    if (!message.trim() || !canSend) return
    if (message.length > MAX_MESSAGE) { setProblem(refusal(t, 'hud.chat2.tooLong')); return }
    if (sendable === 'wait') { setHeld({ at, message, cid: rt.cid, coming: rt.leaving, draft, pics: sending }); return }
    // "open youtube" and nothing else: the tab opens here, inside the press, where every browser allows it
    const site = sending.length ? null : aloneOf(message)?.address
    goOut({ at, message, draft, pics: sending, opened: site ? { address: site, tab: openTab(site) } : undefined })
  }
  // one press goes out as it was pressed: the box and the attachments are emptied only if they are still what was sent
  // (words typed while the press was held stay in the box). "Open settings" and nothing else: the page opens with it, and the
  // message still goes out, so the chat holds what was asked and done
  const goOut = ({ at, message, draft: sentDraft, pics: sentPics = [], opened: tab }) => {
    const page = tab || sentPics.length ? null : aloneOf(message)?.place
    if (rt.actions.send(message, performance.now() - at, { pictures: sentPics.map(p => p.id), opened: page ? { address: page, tab: true } : tab })) {
      if (draft === sentDraft) {
        setDraftRaw('')
        if (inputRef.current?.style) inputRef.current.style.height = 'auto'
      }
      if (sentPics.length) setPics(prev => prev.filter(p => !sentPics.some(q => q.key === p.key)))
      setProblem(null)
      if (page) goTo(page)
    }
  }
  // the held press goes out once the chat it was pressed in is ready, as it was pressed; if another chat has been opened
  // meanwhile the hold is dropped (the words stay in the box), so words never go into a chat they were not typed in; a
  // chat that turns out unable to take words keeps them in the box
  useEffect(() => {
    if (held === null || rt.leaving) return
    // pressed before there was a chat: it belongs to the first one opened, or to the one New chat made, and to no other
    if (held.cid === null && rt.cid) { setHeld(held.coming && rt.cid !== rt.made ? null : { ...held, cid: rt.cid }); return }
    if (held.cid !== rt.cid) { setHeld(null); return }
    if (sendable === 'wait') return
    setHeld(null)
    if (sendable === 'yes') goOut(held)
  }, [held, sendable, rt.cid, rt.leaving]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (rt.cid) {
      const taskId = calendarIn(rt.cid)
      if (taskId) setOpened({ taskId, cid: rt.cid })
    }
  }, [rt.cid, setOpened])
  const open = useCallback((what) => {
    if (what.addCalendar) return setOpened({ taskId: what.taskId, cid: rt.cid })
    if (what.taskId) {
      const params = new URLSearchParams({ task: what.taskId })
      if (what.editDate) params.set('edit', '1')
      return openPlace('/tasks?' + params)
    }
    if (what.resultId) setOpened(what.resultId)
    else if (what.jump && typeof document !== 'undefined') {
      const el = document.getElementById(`chat2-request-${what.jump}`)
      const answer = el?.querySelector('[data-testid="chat2-answer"]')
      if (!answer) return
      // A jump is a person's scroll, including when the notice disappears and resizes the column.
      restoring.current = null
      felt()
      answer.scrollIntoView({ block: 'start' })
      el.focus({ preventScroll: true })
    }
  }, [setOpened, openPlace, rt.cid])
  const goTo = useGo(open)
  // Editing the draft leaves the saved exchanges and their controls unchanged.
  // An erased source can be absent from the event stream under the derivative privacy policy.
  // A mark is still visible to this chat's readers. Never reconstruct the exchange from cached words.
  const missingMarks = rt.head?.marks?.filter(m => m.kind === 'erased' && !rt.state.requests[m.turn_id]) || []
  const exchanges = useMemo(() => rows.map(row => {
    const item = <RequestRow row={row} rt={rt} pictures={sentPictures[row.request.id]} onWork={onWork} backend={backend} onOpen={open} t={t} formats={formats}
      workspaceRole={workspaceRole} cloudKey={cloudKey} onConnections={onConnections} instead={instead} ready={ready}
      checking={checking?.id === row.request.id ? checking : null} checkedHere={latestId === row.request.id} />
    if (!row.late) return <li key={row.key}>{item}</li>
    const receipt = JSON.stringify([getWorkspaceId(), rt.me, rt.cid, row.request.id, row.at])
    return <LateNotice key={receipt} receipt={receipt} id={row.request.id}>{item}</LateNotice>
  }), [rows, rt, onWork, backend, open, t, formats, workspaceRole, checking, latestId, cloudKey, onConnections, sentPictures, instead, ready])
  const files = pics.filter(item => item.size != null)
  const previews = pics.filter(item => item.size == null)
  const preview = item => <ComposerPicture key={item.key} item={item} backend={backend} cid={rt.cid} onRemove={() => removePicture(item)} />

  return (
    <RequestProvider rt={rt} backend={backend} phone={phone} inputRef={inputRef}>
    <div className="hud-chat" style={{ display: visible ? 'contents' : 'none' }}>
      {dragging ? (
        <div data-hud="drop" style={{ position: 'fixed', inset: 0, zIndex: 999, display: 'flex', flexDirection: 'column', alignItems: 'center',
          justifyContent: 'center', background: a('shade', 0.75), backdropFilter: 'blur(6px)', border: `2px dashed ${a(ACCENT, 0.5)}`,
          pointerEvents: 'none' }}>
          <div style={{ color: c(ACCENT), fontSize: '16px', letterSpacing: '0.12em', fontFamily: 'var(--font-ui)' }}>{t('hud.chat.drop')}</div>
          <div style={{ color: c('slate-light'), fontSize: '11px', marginTop: '6px', letterSpacing: '0.06em' }}>{t('hud.chat.dropKinds')}</div>
        </div>
      ) : null}
      <input ref={filesRef} type="file" multiple accept="*/*,application/pdf,.pdf,image/jpeg,image/png,image/webp,image/gif" style={{ display: 'none' }} tabIndex={-1} aria-hidden="true"
        onChange={async e => { await takeFiles(Array.from(e.target.files || [])); e.target.value = '' }} />

      <div className="kalmex-chat-panel" data-hud="chat-panel" data-testid="chat2" data-phone={phone ? 'true' : undefined}
        data-chat-id={rt.cid || undefined} style={phone ? {
          // the phone: the grid gives the bar its measured height and the chat the remaining row
          position: 'var(--hud-phone-chat-position, fixed)', top: 'var(--hud-phone-chat-start, 0px)',
          bottom: 0, insetInline: 0, zIndex: 30,
          display: 'flex', flexDirection: 'column', background: 'transparent', paddingBottom: 'env(safe-area-inset-bottom, 0px)',
        } : {
          // beside the docked orb: the room the HUD's fixed parts leave (hud.css --hud-chat-*, S28 - CHAT-PANEL-NARROW)
          bottom: 'var(--chat-bottom)', '--chat-bottom': orbRight ? 'var(--hud-chat-bottom)' : '24px',
          ...(orbRight ? { insetInlineStart: 'var(--hud-chat-start)', insetInlineEnd: 'var(--hud-chat-end)',
            maxHeight: 'var(--hud-chat-max)' }
            : { insetInlineStart: '50%', transform: 'translateX(-50%)', width: 'min(1200px, calc(100vw - 32px))' }),
          height: hasRows ? 'calc(100% - var(--chat-bottom))' : 'auto', display: 'flex', flexDirection: 'column',
          position: 'fixed', zIndex: 30, background: 'transparent', borderRadius: '18px', animation: 'chatPanelIn 0.28s ease-out',
        }}>
        <CheckingAnnouncement visible={checking?.visible} t={t} />
        {status === 'reconnecting' ? (
          <div className="k-glass" data-hud="reconnecting" style={{ position: 'absolute', insetInline: 12,
            // The empty desktop panel is only as tall as the composer. Keep the notice above it.
            ...(phone || hasRows ? { top: 8 } : { bottom: 'calc(100% + 8px)' }),
            marginInline: 'auto', width: 'fit-content', maxWidth: 'calc(100% - 24px)', padding: '6px 12px',
            borderRadius: 12, zIndex: 2, pointerEvents: 'none' }}>
            <StatusLine role="status" data-testid="chat2-reconnecting">{t('chat.reconnecting')}</StatusLine>
          </div>
        ) : null}
        {hasRows ? (
          <div ref={transcript} role="log" aria-live="polite" aria-label={t('hud.chat.transcript')}
            data-hud="transcript" style={{
              // A fractional hit just inside the scroll clip can also hit the adjacent glass.
              // Give the transcript priority up to its edge. The composer owns everything below it.
              flex: '1 1 0', minHeight: 0, zIndex: 1,
              overflowY: 'auto', overflowX: 'hidden', padding: '12px 0 8px', marginInline: phone ? 10 : 0,
              overscrollBehavior: 'contain', WebkitOverflowScrolling: 'touch', display: 'flex', flexDirection: 'column', gap: '12px',
              scrollbarWidth: 'thin', scrollbarColor: `${a(ACCENT, 0.35)} transparent`,
              // the top edge fades, so a line scrolled under it is never cut in half (F7); the bottom edge fades too while
              // the person reads above the newest line (S18 lows, item 3)
              maskImage: fadeEnd ? FADE_BOTH : FADE_TOP,
              WebkitMaskImage: fadeEnd ? FADE_BOTH : FADE_TOP,
            }}>
            <ol data-testid="chat2-column" style={{ listStyle: 'none', margin: 0, marginTop: 'auto', padding: 0, display: 'flex', flexDirection: 'column', gap: '12px' }}>
              {missingMarks.map((mark, i) => <li key={mark.turn_id + i}><FactMark mark={mark} /></li>)}
              <RepairContext.Provider value={{ ...repairs, repeat, ready: sendable === 'yes' && status === 'live' }}>{exchanges}</RepairContext.Provider>
              {outboxRows.map(look => <li key={`outbox:${look.of.id}`}><UnconfirmedRow look={look} rt={rt} t={t} backend={backend}
                checking={checking?.id === look.of.id ? checking : null} /></li>)}
            </ol>
            {oldChat ? (
              <StatusLine pulse={false} data-testid="chat2-old-chat" end={onHistory ? <Button compact variant="ghost" vanish={false}
                data-testid="chat2-old-chat-open" onClick={onHistory}>{t('hud.chat2.oldChatOpen')}</Button> : null}>
                {t('hud.chat2.oldChat')}
              </StatusLine>
            ) : null}
            {gone?.error ? (
              <Refusal value={refusalOf(t, gone.error, 'refusal.fallback.historyThread')} look="chip">
                {(onClose || onHistory) && <Button variant="ghost" onClick={onClose || onHistory}>{t('history.back')}</Button>}
                {canRetryRead(gone.error) && <Button variant="ghost" onClick={rt.actions.retryOpen}>{t('history.tryAgain')}</Button>}
              </Refusal>
            ) : gone ? <ChatOutcome outcome={gone} onRestore={() => { void rt.actions.restoreOpen() }} /> : null}
          </div>
        ) : null}
        {phone ? <div style={{ flex: '1 1 0' }} hidden={hasRows} /> : null}
        <Beside key={rt.cid} t={t}><RequestPanel rt={rt} backend={backend} t={t} workspaceRole={workspaceRole} onWork={onWork}
          flowOn={flowOn} onFlowClose={onFlowClose} phone={phone} /></Beside>
        <div className="k-glass k-glass--input k-composer" data-hud="composer" style={{ padding: phone ? '12px 14px' : '12px 20px',
          marginBottom: phone ? 10 : 0, flex: 'none' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <button type="button" data-testid="chat-attach" aria-label={t('hud.chat.attach')} title={t('hud.chat.attach')}
              onClick={() => filesRef.current?.click()} disabled={!canSend} className="hud-dim-button"
              style={{ background: 'transparent', border: 'none', cursor: 'pointer', width: phone ? 'var(--k-touch)' : 28, height: phone ? 'var(--k-touch)' : 28, display: 'flex', alignItems: 'center',
                justifyContent: 'center', '--hud-dim': pics.length ? 1 : 0.5, transition: 'opacity 0.2s', position: 'relative' }}>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"
                style={{ stroke: pics.length ? c(ACCENT) : c('icon-idle') }}>
                <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/>
              </svg>
            </button>
          </div>
          <textarea ref={inputRef} data-testid="chat2-input" className="hud-chat-input k-composer__text" aria-label={t('hud.chat.inputLabel')} value={draft}
            disabled={!canSend} maxLength={MAX_MESSAGE}
            onChange={e => setDraft(e.target.value)}
            onFocus={() => { if (ai?.local) rt.warm.schedule() }}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(e.timeStamp) }
              if (e.key === 'Escape') { e.stopPropagation(); inputRef.current?.blur() }
            }}
            onPaste={e => {
              const found = Array.from(e.clipboardData?.items || []).filter(it => it.kind === 'file')
                .map(it => it.getAsFile()).filter(Boolean)
              if (found.length) { e.preventDefault(); void takeFiles(found) }
            }}
            placeholder={t('hud.chat.placeholder')} dir="auto" rows={1} spellCheck
            style={{ background: 'transparent', border: 'none', color: c('text'), fontSize: '13px', fontFamily: "'Inter', 'Heebo', sans-serif",
              caretColor: c(ACCENT), resize: 'none', overflowX: 'hidden', overflowY: 'auto', lineHeight: '1.55', padding: '2px 0', scrollbarWidth: 'none',
              // its height is measured and set at once (the fit above): a transition on it would be measured half-way
              maxHeight: '120px', transitionProperty: 'none' }} />
          {/* the quick select, beside Send: the composer's tools after the text box (the kit's composer moves them to a
              line of their own when the text box would be narrower than the kit's minimum; on a phone the words take the
              first line, chat.css) */}
          {previews.length ? (
            <div data-hud="picture-previews" data-testid="chat-pictures" style={{ display: 'flex', gap: 10, flexWrap: 'wrap', paddingBlock: '8px 2px',
              paddingInline: '0 8px', flexBasis: '100%', maxHeight: '25vh', overflowY: 'auto' }}>
              {previews.map(preview)}
            </div>
          ) : null}
          {pics.some(p => p.size == null && !p.page_count && p.mime !== 'application/pdf') && noSight ? (
            <div role="status" data-testid="chat-picture-nosight" style={{ display: 'flex', alignItems: 'center', gap: 8, flexBasis: '100%', fontSize: 11, color: c('send-error') }}>
              <span>{t('hud.chat.pictureNoSight')}</span>
              {onModels ? <Button compact variant="ghost" vanish={false} onClick={onModels}>{t('hud.chat.pictureChangeModel')}</Button> : null}
            </div>
          ) : null}
          <div className="k-composer__tools" style={phone ? { flex: '1 1 0', justifyContent: 'flex-end' } : files.length ? { flexBasis: '100%' } : undefined}>
            {files.length ? (
              <SideScroll data-hud="attachments">
                <div style={{ display: 'flex', gap: 6, width: 'max-content' }}>{files.map(preview)}</div>
              </SideScroll>
            ) : null}
            <div data-hud="composer-model" style={{ display: 'flex', alignItems: 'center', gap: '8px',
              ...(files.length ? { marginInlineStart: 'auto', flex: 'none' } : {}) }}>
              <ConversationMeter key={rt.cid} meter={rt.gone ? null : rt.meter} />
              <QuickSelect backend={backend} chat={rt.cid} view={modelView} onRead={() => setModelReads(n => n + 1)} instead={instead} onAll={onModels} ai={ai} />
            </div>
            <IconButton icon="up" data-testid="chat2-send" label={t('hud.chat.send')} title={t('hud.chat.send')}
              disabled={!canSend || held !== null || !(draft.trim() || pics.length) || pics.some(p => p.state !== 'ready')}
              aria-busy={held !== null || pics.some(p => p.state === 'uploading') ? 'true' : undefined}
              onClick={(e) => send(e?.timeStamp)} />
          </div>
          <Refusal value={problem} look="inline" data-testid="chat2-composer-problem" style={{ fontSize: 11, color: c('send-error') }} />
          {readOnly ? <span role="status" data-testid="chat2-read-only" style={{ fontSize: 11, color: c('text-dim') }}>{t('hud.chat2.readOnly')}</span> : null}
        </div>
      </div>
      {opened?.taskId && opened.cid === rt.cid && <TaskCalendar key={opened.taskId}
        backend={backend} {...opened} role={workspaceRole} close={() => setOpened(null)} />}
      {typeof opened === 'string' && <ResultView backend={backend} resultId={opened} onClose={() => setOpened(null)} />}
    </div>
    </RequestProvider>
  )
}

/** The screen with its own runtime (the phone's, and every test that renders the screen alone). */
export default function OwnChatScreen({ backend, delivery = NO_OPTIONS, me = getWorkspacePerson(), ...rest }) {
  const runtime = useChatRuntime({ backend, delivery, me })
  return <ChatScreen runtime={runtime} backend={backend} {...rest} />
}
