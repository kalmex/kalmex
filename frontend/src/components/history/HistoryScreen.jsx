import { useTranslation } from 'react-i18next'
// Chat history: a plain list of the person's chats and saved results, built only from
// the interface kit (lib/kit.js). Open a chat: its messages in pages, the older ones on request or as
// you scroll up. Open a result: exactly what was delivered when the work finished, its model and cost,
// without running anything again. The author shares a chat or a result with the business or makes it
// private again; a reply that did not finish says so, read only (it is retried in the chat). English and Hebrew (right
// to left). The HUD chat mode uses the same API and lib/historyThread.js. The shell's /history
// route (shell/screens/History.jsx) hands it the API made on the shell's backend client.
import { useResultVisit } from './useResultVisit.js'
import { refusal, refusalKey, refusalOf } from '../../shell/backend/refusal.js'
import { canRetryRead } from '../../shell/backend/readJson.js'
import { useReadSignal } from '../../shell/backend/useReadSignal.js'
import { Refusal } from '../../shell/ui/refusal.jsx'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { dirOf, formatCost, formatWhen, langOf, lines, mergeOlder, t as text, titleOf } from '../../lib/historyThread'
import { Data, Document, DocumentLink, HistoryNav, ListLink, Markdown, Bar, Button, Chip, Cluster, Hint, IconButton, Label, Meta, Note, Page, Panel, Section, Stack, StageBackground, Text, Title, useKitFrames, Segments, Segment, QuietButton } from '../../lib/kit'

import { markdownBlocks, markdownTitle, markdownSources } from '../../../../packages/kalmex-ui/src/js/markdown.js'
import { SearchProof } from '../../hud/chat2/SearchProof.jsx'
import { sourceName } from '../../../../packages/kalmex-ui/src/js/sourceLinks.js'
import { ChatOutcome } from '../ChatOutcome.jsx'
import { ThreadList } from './ThreadList.jsx'
import { usePlaces, usePlaceState } from '../../shell/places/Places.jsx'
import { ChatTitle } from './ChatTitle.jsx'

function pickLang() {
  try {
    const asked = new URLSearchParams(window.location.search).get('lang')
    if (asked) return langOf(asked)
    const saved = window.localStorage?.getItem('kalmex_history_lang')
    if (saved) return langOf(saved)
  } catch { /* not in a browser */ }
  try { return langOf(navigator.language) } catch { return 'en' }
}

function Paragraphs({ words }) {
  const parts = String(words || '').split(/\n{2,}/).map(p => p.trim()).filter(Boolean)
  // a message keeps its own direction (an English message in the Hebrew screen, and the other way)
  return <Data of="person" block>{parts.map((p, i) => <Text key={i}>{p}</Text>)}</Data>
}

// A reply that did not finish is part of the chat's record, shown as it was saved; a refusal of this screen (a list,
// a chat or a result that could not be read or changed) is drawn only by the shared refusal part, with its action.
function NotFinished({ children }) {
  return <div data-not-finished=""><Chip state="failed">{children}</Chip></div>
}

import { OpenItemActions, OpenItemsLine } from '../../hud/chat2/rows/OpenItemsLine.jsx'
import { useLive } from '../../live/useLive.js'
import { whenNextRunsOut } from '../../live/oneRead.js'
import { runsOut } from '../../hud/chat2/useOpenItems.js'

// ------------------------------------------------------------------ one chat

function HistoryItems({ line, t, onOpenItem }) {
  if (!line) return null
  return line.listed
    ? <OpenItemActions line={line} t={t} onOpen={onOpenItem} />
    : <OpenItemsLine line={line} t={t} onOpen={onOpenItem} />
}

function ThreadView({ api, onContinue, onOpenItem, id, lang, onBack, onOpenResult, scroller, source }) {
  const { t } = useTranslation()
  const L = (k, v) => text(k, v, lang)
  const reads = useReadSignal()
  const [head, setHead] = useState(null)
  const hasItems = !!head?.open_items && Object.keys(head.open_items).length > 0
  const refreshItems = () => {
    if (!hasItems) return
    api.outcome(id, reads.current).then(o => {
      if (o.state === 'open') setHead(o.head)
      else if (o.state !== 'failed') setOutcome(o)
    }).catch(() => {})
  }
  useLive(['actions.waiting', 'actions.done', 'chats.chats'], refreshItems)
  useEffect(() => whenNextRunsOut(runsOut(head?.open_items), refreshItems), [head]) // eslint-disable-line react-hooks/exhaustive-deps
  const [origin, setOrigin] = useState(null)
  const request = origin?.inputs?.owner_request || origin?.inputs?.request
  useEffect(() => {
    let live = true
    if (source) api.openResult(source, reads.current).then(o => { if (live && o.state === 'open') setOrigin(o.value) }).catch(() => {})
    return () => { live = false }
  }, [api, source])
  const [messages, setMessages] = useState([])
  const [shownBefore, keepShown] = usePlaceState('messages', 0)
  useEffect(() => { if (messages.length) keepShown(messages.length) }, [messages.length, keepShown])
  const [older, setOlder] = useState(null)        // cursor of the next older page; null at the start
  const [busy, setBusy] = useState('')
  const [error, setError] = useState(null)
  // opening the chat (lib/chatOutcome.js): open, in my trash (Restore), or not found; `opened` reads it again
  const [outcome, setOutcome] = useState(null)
  const [opened, setOpened] = useState(0)
  const [retry, setRetry] = useState(false)
  const [olderError, setOlderError] = useState(null)
  const top = useRef(null)
  // A chat opens at its newest message; an older page goes in above without moving what the person
  // is reading (the distance from the bottom is kept). Only then does scrolling up load the next one.
  const place = useRef({ mode: 'bottom', fromBottom: 0 })
  const [armed, setArmed] = useState(false)
  useLayoutEffect(() => {
    const el = scroller?.current
    if (!el || !messages.length) return
    const { mode, fromBottom } = place.current
    if (mode === 'bottom' && !source) el.scrollTop = el.scrollHeight
    else if (mode === 'keep') el.scrollTop = el.scrollHeight - fromBottom
    place.current = { mode: 'none', fromBottom: 0 }
    setArmed(true)
  }, [messages, scroller])


  useEffect(() => {
    let live = true
    setRetry(false); setHead(null); setError(null); setMessages([]); setOlder(null)
    setArmed(false); setOutcome(null); setOlderError(null)
    place.current = { mode: 'bottom', fromBottom: 0 }
    api.outcome(id, reads.current).then(async o => {
      if (!live) return
      if (o.state === 'failed') throw o.error
      if (o.state !== 'open') { setOutcome(o); return }
      let page = await api.messagesPage(id, null, undefined, reads.current)
      // back in a chat that was read further up: as many messages as were shown
      while (live && page.next_before && page.messages.length < shownBefore) {
        const next = await api.messagesPage(id, page.next_before, undefined, reads.current)
        page = { ...page, messages: mergeOlder(page.messages, next.messages), next_before: next.next_before }
      }
      if (!live) return
      setOutcome(o)
      setHead(page.can_write === false ? { ...o.head, can_write: false } : o.head)
      setMessages(page.messages); setOlder(page.next_before)
    }).catch(e => {
      if (!live) return
      setRetry(canRetryRead(e))
      setError(refusalOf(t, e, 'refusal.fallback.historyThread'))
    })
    return () => { live = false }
  }, [api, id, opened, t])

  async function restore() {
    setBusy('restore'); setError(null)
    try { if (await api.restore(id)) setOpened(n => n + 1); else setError(refusal(t, 'refusal.fallback.historyThread')) } finally { setBusy('') }
  }

  const loadOlder = useCallback(async () => {
    if (!older || busy) return
    setBusy('older'); setOlderError(null)
    try {
      const page = await api.messagesPage(id, older, undefined, reads.current)
      const el = scroller?.current
      place.current = { mode: 'keep', fromBottom: el ? el.scrollHeight - el.scrollTop : 0 }
      setMessages(m => mergeOlder(m, page.messages))
      setOlder(page.next_before)
    } catch (e) {
      setOlderError({ value: refusalOf(t, e, 'refusal.fallback.historyOlder'), retry: canRetryRead(e) })
    } finally { setBusy('') }
  }, [api, id, older, busy, t])

  // scrolling up to the top loads the next older page
  useEffect(() => {
    const node = top.current
    if (!node || !armed || olderError || source || typeof IntersectionObserver === 'undefined' || !older) return undefined
    const watch = new IntersectionObserver(entries => { if (entries.some(e => e.isIntersecting)) loadOlder() }, { rootMargin: '200px' })
    watch.observe(node)
    return () => watch.disconnect()
  }, [older, loadOlder, armed, olderError, source])

  useEffect(() => {
    if (!request || !messages.length) return
    const at = Date.parse(origin?.inputs?.requested_at || origin?.completed_at || '')
    const candidates = messages.filter(m => m.role === 'user' && (m.turn_id === origin?.inputs?.turn_id ||
      (String(m.content || '').startsWith(request) && (!Number.isFinite(at) || Date.parse(m.created_at) <= at + 1000))))
    const target = candidates.sort((a,b) => Date.parse(b.created_at) - Date.parse(a.created_at))[0]
    if (target) {
      const node = [...(scroller.current?.querySelectorAll('[data-turn]') || [])].find(n => n.dataset.turn === target.turn_id)
      node?.scrollIntoView({ block: 'start' })
    } else if (older && !busy && !olderError) loadOlder()
  }, [request, origin, messages, older, busy, olderError, loadOlder, scroller])

  async function share(shared) {
    setBusy('share'); setError(null)
    try { const r = await api.shareThread(id, shared); setHead(h => ({ ...h, shared: r.shared })) }
    catch (e) { setError(refusalOf(t, e, 'refusal.fallback.historyShare')) } finally { setBusy('') }
  }

  if (outcome && (outcome.state === 'trashed' || outcome.state === 'not_found')) {
    return <ChatOutcome outcome={outcome} onRestore={restore} busy={busy === 'restore'} />
  }
  if (error && !head) return <Refusal value={error} look="chip">
    {!retry && onBack && <Button variant="ghost" onClick={onBack}>{L('back')}</Button>}
    {retry && <Button variant="ghost" onClick={() => setOpened(n => n + 1)}>{L('tryAgain')}</Button>}
  </Refusal>
  if (!head) return <Hint role="status">{L('loading')}</Hint>
  const shown = lines(messages)
  return (
    <Stack>
      <Bar>
        <Title as="h3"><ChatTitle title={head.title} lang={lang} /></Title>
        <Meta>{L('messages', { count: head.message_count })}</Meta>
      </Bar>
      <Cluster>
        <Chip state={head.shared ? 'done' : 'info'}>{head.shared ? L('sharedChip') : L('privateChip')}</Chip>
        {head.can_write
          ? <Button variant="secondary" pressed={!!head.shared} disabled={busy === 'share'} onClick={() => share(!head.shared)}>{head.shared ? L('unshare') : L('share')}</Button>
          : <Hint>{L('readOnly')}</Hint>}
      </Cluster>
      <Refusal value={error} look="chip" />
      <Refusal value={olderError?.value} look="chip">
        {onBack && <Button variant="ghost" onClick={onBack}>{L('back')}</Button>}
        {olderError?.retry && <Button variant="ghost" onClick={loadOlder}>{L('tryAgain')}</Button>}
      </Refusal>
      <div ref={top} aria-hidden="true" data-history-top="" />
      {!olderError && (older
        ? <Button variant="ghost" disabled={busy === 'older'} onClick={loadOlder}>{busy === 'older' ? L('loading') : L('loadEarlier')}</Button>
        : <Note>{L('start')}</Note>)}
      <Stack as="ul">
        {shown.map(line => (
          <li key={line.id} data-line={line.kind} data-turn={line.turn}>
            {line.kind === 'message' && (
              <Panel><Label>{line.who === 'you' ? L('you') : L('someone')}</Label><Paragraphs words={line.words} /><Meta><Data of="business">{formatWhen(line.at, lang)}</Data></Meta></Panel>
            )}
            {line.kind === 'answer' && (
              <Panel><Label tone="gold">{L('kalmex')}</Label><Markdown text={line.words} of="model" rules={{ sentenceEnds: L('markdownSentenceEnds') }} />
                <HistoryItems line={head.open_items?.[line.turn]} t={t} onOpenItem={onOpenItem} /></Panel>
            )}
            {line.kind === 'writing' && <Hint role="status">{L('writing')}</Hint>}
            {line.kind === 'retried' && <Hint>{L('retried')}</Hint>}
            {/* read only: a reply that did not finish is retried in the chat itself, never from here*/}
            {line.kind === 'not-finished' && <NotFinished>
              {line.failureCode ? t(refusalKey(line.failureCode)) :
                line.paused && line.words ? <Data of="model">{line.words}</Data> : L('notFinished')}
            </NotFinished>}
          </li>
        ))}
      </Stack>
      {head.can_write === true && onContinue && <Cluster>
        <Button variant="main" onClick={() => onContinue(id)}>{L('continueChat')}</Button>
      </Cluster>}
      {head.results?.length > 0 && (
        <Section label={L('resultsOf')}>
          <Stack as="ul">
            {head.results.map(r => (
              <li key={r.id}>
                <Cluster>
                  {L(`kinds.${r.kind}`) && <Chip>{L(`kinds.${r.kind}`)}</Chip>}
                  <Button variant="secondary" onClick={() => onOpenResult(r.id)}><Data of="model">{r.title}</Data></Button>
                  <Meta><Data of="business">{formatWhen(r.completed_at, lang)}</Data></Meta>
                </Cluster>
              </li>
            ))}
          </Stack>
        </Section>
      )}
    </Stack>
  )
}

// ------------------------------------------------------------------ results

function ResultList({ api, active, onBack, lang, onOpen, href }) {
  const { t } = useTranslation()
  const L = (k, v) => text(k, v, lang)
  const [state, setState] = useState({ results: [], next: 0, loading: true })
  const [refused, setRefused] = useState(null)
  const reads = useReadSignal(active)
  const [rows, keepRows] = usePlaceState('rows:results', 0)
  useEffect(() => { if (active && state.results.length) keepRows(state.results.length) }, [active, state.results.length, keepRows])
  const load = useCallback(async (offset = 0) => {
    const signal = reads.current
    if (signal.aborted) return
    setState(s => ({ ...s, loading: true })); setRefused(null)
    try {
      let page = await api.listResults({ offset }, signal)
      while (!offset && page.next_offset != null && page.results.length < rows && !signal.aborted) {
        const next = await api.listResults({ offset: page.next_offset }, signal)
        page = { results: [...page.results, ...next.results], next_offset: next.next_offset }
      }
      if (signal.aborted) return
      const results = page.results
      setState(s => ({ results: (offset ? [...s.results, ...results.filter(x => !s.results.some(y => y.id === x.id))] : results)
        .sort((a, b) => String(b.completed_at).localeCompare(String(a.completed_at))), next: page.next_offset, loading: false }))
    } catch (e) {
      if (signal.aborted) return
      setState(s => ({ ...s, loading: false, retryOffset: canRetryRead(e) ? offset : null }))
      setRefused(refusalOf(t, e, 'refusal.fallback.historyResults'))
    }
  }, [api, t])
  useEffect(() => { if (active && state.loading) load(state.next) }, [active, load])
  if (refused) return <Refusal value={refused} look="chip">
    {onBack && <Button variant="ghost" onClick={onBack}>{L('back')}</Button>}
    {state.retryOffset != null && <Button variant="ghost" onClick={() => load(state.retryOffset)}>{L('tryAgain')}</Button>}
  </Refusal>
  if (!state.loading && !state.results.length) return <Note>{L('emptyResults')}</Note>
  return (
    <Stack>
      <Stack aria-label={L('results')}>
        {state.results.map(r => <ListLink key={r.id} href={href({ result: r.id, tab: 'results' })}
          onClick={e => onOpen(r.id, e)} data-result={r.id}
          title={r.report_title ? <Data of="model">{r.report_title}</Data> : L('resultTitle')}
          meta={<><Data of="business">{formatWhen(r.completed_at, lang)}</Data>{' - '}{r.conversation_title ? L('fromChat', { title: r.conversation_title }) : L('chatUnavailable')}</>}
          preview={<Data of="model">{r.preview}</Data>} />)}
      </Stack>
      {state.loading && <Hint role="status">{L('loading')}</Hint>}
      {!state.loading && state.next != null && <Button variant="ghost" onClick={() => load(state.next)}>{L('loadEarlier')}</Button>}
    </Stack>
  )
}

function ResultView({ api, id, lang, onBack, onOpenThread, onOpenTrash, href }) {
  const { t } = useTranslation()
  const L = (k, v) => text(k, v, lang)
  const [opened, setOpened] = useState(0)
  const [retry, setRetry] = useState(false)
  const [result, setResult] = useState(null)
  const report = useResultVisit(result?.mine && result.work_id, api.visitResult)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)
  const [chat, setChat] = useState(null)
  const [gone, setGone] = useState(null)       // the one outcome of a Result that cannot be given (lib/chatOutcome.js)
  useEffect(() => {
    let live = true
    const controller = new AbortController()
    setRetry(false); setResult(null); setChat(null); setError(null); setCopied(false); setGone(null)
    api.openResult(id, controller.signal).then(async o => {
      if (!live) return
      if (o.state === 'unavailable') { setGone(o); return }
      if (o.state !== 'open') throw o.error
      const r = o.value
      setResult(r)
      if (r.conversation_id) {
        const o = await api.outcome(r.conversation_id, controller.signal).catch(() => null)
        if (live) setChat(o && o.state === 'open' ? o.head : null)
      }
    }).catch(e => {
      if (!live) return
      setRetry(canRetryRead(e))
      setError(refusalOf(t, e, 'refusal.fallback.historyResult'))
    })
    return () => { live = false; controller.abort() }
  }, [api, id, t, opened])
  async function share(shared) {
    setBusy(true); setError(null)
    try { const r = await api.shareResult(id, shared); setResult(x => ({ ...x, shared: r.shared })) }
    catch (e) { setError(refusalOf(t, e, 'refusal.fallback.historyResultShare')) } finally { setBusy(false) }
  }
  if (gone) return <ChatOutcome outcome={gone} onOpenTrash={onOpenTrash} />
  if (error && !result) return <Refusal value={error} look="chip">
    {!retry && onBack && <Button variant="ghost" onClick={onBack}>{L('back')}</Button>}
    {retry && <Button variant="ghost" onClick={() => setOpened(n => n + 1)}>{L('tryAgain')}</Button>}
  </Refusal>
  if (!result) return <Hint role="status">{L('loading')}</Hint>
  const asked = result.inputs?.owner_request || result.inputs?.request || ''
  const ownTitle = markdownTitle(result.answer, '')
  const title = ownTitle || L('resultTitle')
  const sources = markdownSources(result.answer)
  async function copy() {
    try { await navigator.clipboard.writeText(result.answer || ''); setCopied(true) }
    catch { setError(refusal(t, 'history.copyFailed')) }
  }
  function download() {
    const url = URL.createObjectURL(new Blob([result.answer || ''], { type: 'text/markdown;charset=utf-8' }))
    const a = document.createElement('a'); a.href = url; a.download = `${title.replace(/[^\p{L}\p{N} ._-]/gu, '').slice(0, 80) || 'report'}.md`
    a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  return <Document><Stack>
    <Title as="h1">{ownTitle ? <Data of="model">{ownTitle}</Data> : L('resultTitle')}</Title>
    <Meta><Data of="business">{formatWhen(result.completed_at, lang)}</Data></Meta>
    {chat ? <DocumentLink href={href({ thread: chat.id, source: result.id, tab: 'results' })}
      onClick={e => onOpenThread(chat.id, e, result.id)}>{L('fromChat', { title: titleOf(chat.title, lang) })}</DocumentLink> : <Meta>{L('chatUnavailable')}</Meta>}
    <Cluster>
      {onBack && <QuietButton onClick={onBack}>{L('back')}</QuietButton>}
      <IconButton icon={copied ? 'check' : 'copy'} label={copied ? L('copied') : L('copy')} onClick={copy} />
      <IconButton icon="save" label={L('download')} onClick={download} />
    </Cluster>
    {result.can_share ? <Segments label={L('sharing')}>
      <Segment on={!result.shared} disabled={busy} onClick={() => share(false)}>{L('privateChip')}</Segment>
      <Segment on={!!result.shared} disabled={busy} onClick={() => share(true)}>{L('share')}</Segment>
    </Segments> : <Meta>{result.shared ? L('sharedChip') : L('privateChip')}</Meta>}
    <Refusal value={error} look="chip" />
    <div ref={report} data-report-body=""><Markdown text={result.answer} of="model" skipTitle headingOffset={1 - (markdownBlocks(result.answer).find(b => b.type === 'heading')?.level || 1)} rules={{ sentenceEnds: L('markdownSentenceEnds') }} /></div>
    <SearchProof result={result} api={api} />
    {sources.length > 0 && <section aria-label={L('sources')}><Title as="h2">{L('sources')}</Title>
      <Stack as="ul">{sources.map(url => <li key={url}><DocumentLink href={url}><Data of="model">{sourceName(url)}</Data></DocumentLink></li>)}</Stack>
    </section>}
    <Panel>
      <Label>{L('asked')}</Label><Paragraphs words={asked} />
      <Label>{L('model')}</Label><Text><Data of="business">{result.model || '-'}</Data></Text>
      {/* the request's settled ledger total (backend services/chat_history.py _cost_of, ledger.request_cost); no
          amount when none is recorded or a charge is still open, never $0 for no record*/}
      <Label>{L('cost')}</Label><Text data-testid="history-result-cost" data-basis={result.cost_basis || 'none'}>{result.cost_usd == null
        ? L(`costBasis.${result.cost_basis || 'none'}`)
        : <><Data of="business">{formatCost(result.cost_usd, lang)}</Data>{` (${L(`costBasis.${result.cost_basis || 'none'}`)})`}</>}</Text>
    </Panel>
    <Note>{L('reopenNote')}</Note>
  </Stack></Document>
}

// ------------------------------------------------------------------ the screen

// A chat and a result are places of their own on the path of opened places (shell/places/Places.jsx), each with its
// address: Back from one is the list as it was left. The list's tab is part of the list, not a place.
const addressOf = values => `/history?${new URLSearchParams(Object.entries(values).filter(([, v]) => v != null))}`
const routeOf = address => {
  const q = new URLSearchParams(address.split('?')[1])
  return { tab: ['mine', 'shared', 'results'].includes(q.get('tab')) ? q.get('tab') : 'mine', thread: q.get('thread'), result: q.get('result'), source: q.get('source') }
}

export default function HistoryScreen({ api, lang: wanted, onContinue, onOpenTrash, onOpenItem }) {
  const frames = useKitFrames()
  const scroller = useRef(null)
  const rootRef = useCallback(node => { frames(node); scroller.current = node }, [frames])
  const lang = langOf(wanted || pickLang())   // the shell's language (My preferences, the login switch)
  const { address, open, rename, onBack, onClose } = usePlaces()
  const { tab, thread, result, source } = routeOf(address)
  const move = (next, event) => {
    if (event && (event.button > 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey)) return
    event?.preventDefault()
    open(addressOf({ tab, ...next }))
  }
  useLayoutEffect(() => { if (scroller.current) scroller.current.scrollTop = 0 }, [thread, result, tab])
  const L = (k, v) => text(k, v, lang)
  return (
    <div ref={rootRef} dir={dirOf(lang)} lang={lang} className="k-stage fixed inset-0 z-[60] overflow-y-auto">
      <StageBackground />
      <Page screen>
        <div className="mx-auto w-full max-w-3xl">
          <Section label={L('label')} title={L('title')}>
            <HistoryNav>
              {onBack && <IconButton icon="back" label={L('back')} data-k-back="" onClick={onBack} />}
              <IconButton icon="close" label={L('close')} data-k-close="" onClick={onClose} />
            </HistoryNav>
            {!thread && !result && <Segments tabs label={L('label')}>
              {['mine', 'shared', 'results'].map(value => <Segment key={value} tab on={tab === value} onClick={() => rename(addressOf({ tab: value }))}>{L(value)}</Segment>)}
            </Segments>}
            {result && <ResultView key={result} onOpenTrash={onOpenTrash} api={api} id={result} lang={lang} href={addressOf} onBack={onBack}
              onOpenThread={(id,e,source) => move({ tab, thread: id, source }, e)} />}
            {thread && !result && <ThreadView onContinue={onContinue} key={thread} api={api} id={thread} lang={lang} source={source} scroller={scroller} onBack={onBack} onOpenItem={onOpenItem && ((cid, rid) => onOpenItem({ chat_id: cid, request_id: rid }))} onOpenResult={id => move({ tab, result: id })} />}
            <div hidden={!!thread || !!result || tab !== 'results'}><ResultList active={!thread && !result && tab === 'results'} onBack={onBack} api={api} lang={lang} href={addressOf} onOpen={(id,e) => move({ tab: 'results', result: id }, e)} /></div>
            {['mine', 'shared'].map(scope => <div key={scope} hidden={!!thread || !!result || tab !== scope}>
              <ThreadList active={!thread && !result && tab === scope} onBack={onBack} api={api} scope={scope} lang={lang} href={addressOf} onOpen={(id,e) => move({ tab: scope, thread: id }, e)} />
            </div>)}
          </Section>
        </div>
      </Page>
    </div>
  )
}
