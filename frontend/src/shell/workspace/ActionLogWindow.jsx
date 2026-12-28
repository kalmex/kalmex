// The Action log, a kit window opened from Businesses beside Background work (Back returns
// there, X closes): what Kalmex did for the open business, newest first, in pages of 30 lines, drawn by the one part the
// chat uses too (ActionRecord.jsx: each line opens to the thing, its message and what may be done with it). Every number
// is the registry's one read of it (actions.done, GET /background/actions), so the chat's answer, this window and the
// home screen's lines agree. An owner or admin sees an action in a chat they may not read as its time, outcome and cost
// only. It stays current by itself (useLive: a receipt, an approval or a piece of work changed).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Window, Button, FormRow, Choice, Hint, Stack } from '@kalmex/ui/react'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { usePlaceState } from '../places/Places.jsx'
import { refusalOf } from '../backend/refusal.js'
import { Refusal } from '../ui/pieces.jsx'
import { useLive } from '../../live/useLive.js'
import { tellTabs } from '../../lib/tabs.js'
import { createActionLogClient, OUTCOMES } from './actionLogClient.js'
import { ActionRecord } from './ActionRecord.jsx'

export function ActionLogWindow({ onClose, onBack, onOpenChat, initialOutcome }) {
  const { t } = useTranslation()
  const { workspace, backend } = useWorkspace()
  const client = useMemo(() => createActionLogClient({ backend }), [backend])
  const [outcome, setOutcome] = usePlaceState('outcome', OUTCOMES.includes(initialOutcome) ? initialOutcome : 'all')
  const [rows, setRows] = useState(null)
  const [counts, setCounts] = useState(null)
  const [attention, setAttention] = useState(0)
  const [next, setNext] = useState(null)
  const [cut, setCut] = useState(false)
  const [problem, setProblem] = useState(null)
  const [busy, setBusy] = useState(false)
  const visited = useRef(null)
  const [visitFailed, setVisitFailed] = useState(false)
  const loaded = useRef(0)
  const turn = useRef(0)
  const workspaceId = workspace && workspace.id
  const filter = outcome === 'all' ? undefined : outcome

  // the first page, or (a live note) as many rows as are on screen read again; only the newest read is drawn
  const load = useCallback(async () => {
    const mine = ++turn.current
    try {
      const visit = visited.current !== workspaceId
      const target = Math.max(30, loaded.current)
      let got = await client.page({ outcome: filter, visit, limit: Math.min(100, target), offset: 0 })
      // A live refresh should not remove the bottom of a long list while the person is reading it.
      while (mine === turn.current && got.next_offset != null && got.rows.length < target) {
        const page = await client.page({ outcome: filter, offset: got.next_offset, limit: Math.min(100, target - got.rows.length) })
        if (!page.rows.length) break
        got = { ...got, ...page, rows: [...got.rows, ...page.rows] }
      }
      if (mine !== turn.current) return
      if (visit) {
        visited.current = workspaceId
        setVisitFailed(got.visit_saved === false)
        tellTabs('kalmex-result-read')
      }
      loaded.current = got.rows.length
      setRows(got.rows); setCounts(got.counts); setAttention(got.needs_you || 0); setNext(got.next_offset); setCut(!!got.cut); setProblem(null)
    } catch (e) {
      if (mine === turn.current && (e.status === 401 || e.status === 403)) {
        setRows(null); setCounts(null); setNext(null); setCut(false)
      }
      if (mine === turn.current) setProblem(refusalOf(t, e, 'ws.ops.loadFailed', { codes: { role_required: 'ws.ops.notAllowed' } }))
    }
  }, [client, filter, t, workspaceId])
  useEffect(() => {
    loaded.current = 0
    setRows(null); setNext(null); setCut(false); setProblem(null)
    if (workspaceId) load()
    return () => { turn.current++ }
  }, [load, workspaceId])
  useLive(['actions.done', 'actions.waiting', 'work.items', 'costs.charges', 'team.members'], load, () => {
    turn.current++
    setRows(null); setCounts(null); setNext(null)
  })

  async function more() {
    const mine = turn.current
    setBusy(true)
    try {
      const got = await client.page({ outcome: filter, limit: 30, offset: next })
      if (mine !== turn.current) return
      setProblem(null)
      loaded.current += got.rows.length
      setRows((old) => [...(old || []), ...got.rows]); setCounts(got.counts); setAttention(got.needs_you || 0); setNext(got.next_offset); setCut(!!got.cut)
    } catch (e) { if (mine === turn.current) setProblem(refusalOf(t, e, 'ws.ops.loadFailed')) } finally { setBusy(false) }
  }

  if (!workspace) return null
  const total = counts ? Object.values(counts).reduce((a, b) => a + b, 0) : 0
  const options = [{ value: 'all', label: t('ws.actions.filter.all', { count: total }) },
    ...OUTCOMES.filter(o => (o === 'attention' && attention) || counts?.[o] || o === outcome || ['done', 'waiting', 'failed'].includes(o)).map((o) => ({ value: o, label: t(`ws.actions.filter.${o}`, { count: o === 'attention' ? attention : counts?.[o] || 0 }) }))]
  return (
    <div data-testid="action-log-window">
      <Window id="action-log" title={t('ws.actions.title', { name: workspace.name })} short={t('ws.actions.titleShort')} onBack={onBack} onClose={onClose}>
        <Stack>
          {visitFailed ? <Hint role="status">{t('ws.actions.visitFailed')}</Hint> : null}
          {counts ? <FormRow label={t('ws.actions.filter')}>
            <Choice label={t('ws.actions.filter')} value={outcome} options={options} onChange={setOutcome} data-testid="action-filter" />
          </FormRow> : null}
          <div role="region" aria-label={t('ws.actions.titleShort')} data-testid="action-rows" data-count={counts ? total : undefined}>
            {rows === null && !problem ? <Hint role="status">{t('ws.actions.loading')}</Hint> : null}
            {rows && !rows.length && !problem ? <Hint data-testid="action-empty">{t(outcome === 'all' ? 'ws.actions.empty' : 'ws.actions.emptyFilter')}</Hint> : null}
            {rows && rows.length ? <ActionRecord lines={rows} backend={backend} onOpenChat={onOpenChat} label={t('ws.actions.titleShort')} /> : null}
            {next != null ? <Button variant="secondary" disabled={busy} aria-busy={busy ? 'true' : undefined} data-testid="action-more" onClick={more}>
              {t('ws.actions.more')}</Button> : null}
            {cut ? <Hint>{t('ws.actions.cut')}</Hint> : null}
          </div>
          <Refusal value={problem} />
          {problem && rows === null ? <Button variant="secondary" onClick={load}>{t('auth.tryAgain')}</Button> : null}
        </Stack>
      </Window>
    </div>
  )
}
