// The list of the person's chats on the History page, in its own file so it is the one screen part of
// the page that shows the chats item: it reads its page of chats (the History API's own
// route) and reads it again when a chat of the business changes (useLive, `chats.chats`; the note carries nothing),
// quietly: the rows shown stay until the new ones come, and the pages already read stay.
// A list that could not be read is drawn only by the shared refusal part (the line the shared selection chose, never
// the server's words), with its Try again, like the results list.
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { formatWhen, t as text } from '../../lib/historyThread'
import { Button, Data, Hint, ListLink, Note, Stack } from '../../lib/kit'
import { ChatTitle } from './ChatTitle.jsx'
import { useLive } from '../../live/useLive.js'
import { refusalOf } from '../../shell/backend/refusal.js'
import { canRetryRead } from '../../shell/backend/readJson.js'
import { useReadSignal } from '../../shell/backend/useReadSignal.js'
import { Refusal } from '../../shell/ui/refusal.jsx'
import { usePlaceState } from '../../shell/places/Places.jsx'

export function ThreadList({ api, active, onBack, scope, lang, onOpen, href }) {
  const { t } = useTranslation()
  const L = (k, v) => text(k, v, lang)
  const [state, setState] = useState({ threads: [], next: 0, loading: true })
  const [refused, setRefused] = useState(null)
  const reads = useReadSignal(active)
  // Back to the list from another page of the app finds as many rows as were shown
  const [rows, keepRows] = usePlaceState(`rows:${scope}`, 0)
  useEffect(() => { if (active && state.threads.length) keepRows(state.threads.length) }, [active, state.threads.length, keepRows])
  const load = useCallback(async (offset = 0) => {
    const signal = reads.current
    if (signal.aborted) return
    setState(s => ({ ...s, loading: true })); setRefused(null)
    try {
      let page = await api.listThreads({ scope, offset }, signal)
      while (!offset && page.next_offset != null && page.threads.length < rows && !signal.aborted) {
        const next = await api.listThreads({ scope, offset: page.next_offset }, signal)
        page = { threads: [...page.threads, ...next.threads.filter(x => !page.threads.some(y => y.id === x.id))], next_offset: next.next_offset }
      }
      if (signal.aborted) return
      setState(s => ({ threads: offset ? [...s.threads, ...page.threads.filter(x => !s.threads.some(y => y.id === x.id))] : page.threads,
                       next: page.next_offset, loading: false }))
    } catch (e) {
      if (signal.aborted) return
      setState(s => ({ ...s, loading: false, retryOffset: canRetryRead(e) ? offset : null }))
      setRefused(refusalOf(t, e, 'refusal.fallback.historyList'))
    }
  }, [api, scope, t]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (active && state.loading) load(state.next) }, [active, load])
  // a chat renamed, started, shared or unshared anywhere in the business: the first page again, quietly (kept rows
  // beyond it stay where they are)
  const pendingRefresh = useRef(false)
  const reread = useCallback(async () => {
    const signal = reads.current
    pendingRefresh.current = true
    if (signal.aborted) return
    try {
      const page = await api.listThreads({ scope, offset: 0 }, signal)
      if (signal.aborted) return
      setState(s => ({ ...s, threads: [...page.threads, ...s.threads.slice(page.threads.length).filter(x => !page.threads.some(y => y.id === x.id))],
                       next: s.threads.length > page.threads.length ? s.next : page.next_offset }))
    } catch { /* a failed reread keeps what is shown */ }
    finally { if (!signal.aborted) pendingRefresh.current = false }
  }, [api, scope])
  useLive(['chats.chats', 'chats.requests'], reread)       // the chat itself, and a new message in it: it moves up
  useEffect(() => {
    if (active && pendingRefresh.current && !state.loading) reread()
  }, [active, reread])
  if (refused) return <Refusal value={refused} look="chip">
    {onBack && <Button variant="ghost" onClick={onBack}>{L('back')}</Button>}
    {state.retryOffset != null && <Button variant="ghost" onClick={() => load(state.retryOffset)}>{L('tryAgain')}</Button>}
  </Refusal>
  if (!state.loading && !state.threads.length) return <Note>{L('empty')}</Note>
  return (
    <Stack>
      <Stack aria-label={L(scope)}>
        {state.threads.map(th => <ListLink key={th.id} href={href({ thread: th.id, tab: scope })}
          onClick={e => onOpen(th.id, e)} data-thread={th.id}
          title={<ChatTitle title={th.title} lang={lang} />}
          meta={<><Data of="business">{formatWhen(th.last_message_at, lang)}</Data>{' - '}{th.shared ? L('sharedChip') : L('privateChip')}</>} />)}
      </Stack>
      {state.loading && <Hint role="status">{L('loading')}</Hint>}
      {!state.loading && state.next != null && <Button variant="ghost" onClick={() => load(state.next)}>{L('loadEarlier')}</Button>}
    </Stack>
  )
}
