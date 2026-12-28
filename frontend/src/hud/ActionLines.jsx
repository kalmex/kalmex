// The three lines about what Kalmex did, in the Overview panel of the main screen and in the command
// deck's Menu. Waiting requests open the same list the corner counts. Finished and failed work still open the Action log.
// The figures are read when the lines appear, when a note says an action changed, and when the person has read a result
// or the log, in this window or in another tab.
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useWorkspace } from '../shell/workspace/WorkspaceProvider.jsx'
import { createActionLogClient } from '../shell/workspace/actionLogClient.js'
import { useLive } from '../live/useLive.js'
import { oneRead } from '../live/oneRead.js'
import { onAnyTab } from '../lib/tabs.js'
import { MenuItem } from '@kalmex/ui/react'
import { ah } from './tokens.js'

import { homeLines as LINES } from './chat2/actionText.js'
import { useWaiting } from './work/waiting.js'

export function ActionLines({ onOpen, menu = false, logOpen = false }) {
  const { t } = useTranslation()
  const { workspace, backend } = useWorkspace()
  const client = useMemo(() => createActionLogClient({ backend }), [backend])
  const [result, setResult] = useState(null)
  const turn = useRef(0)
  const workspaceId = workspace?.id
  const page = result?.client === client && result.workspaceId === workspaceId ? result.page : null
  const waiting = useWaiting()
  const got = !workspaceId || logOpen ? null : { ...page, needs_you: waiting.body?.count }
  const label = (key, word) => key === 'needs_you' && waiting.body?.cut
    ? t('hud.chat2.openItems.cut') : t(word, { count: Number(got[key]) })
  const showing = useRef(false)
  const load = useMemo(() => oneRead(async () => {
    const mine = turn.current
    const page = await client.page({ limit: 0 }).catch(() => null)
    if (mine === turn.current && page) setResult({ page, client, workspaceId })
    return !!page                       // false: the last figures stay and it is asked again
  }, { wanted: () => showing.current }), [client, workspaceId])
  const shows = !!workspaceId && !logOpen
  useEffect(() => {
    if (!shows) return undefined
    showing.current = true
    load()
    const off = onAnyTab('kalmex-result-read', load)
    return () => { showing.current = false; off(); turn.current++; setResult(null) }
  }, [shows, load])
  useLive(['actions.done', 'actions.waiting', 'team.members'], () => (shows ? load() : undefined), () => {
    turn.current++
    setResult(null)
  })
  const shown = got ? LINES.filter(([key]) => Number(got[key]) > 0) : []
  if (!shown.length) return null
  if (menu) return shown.map(([key, outcome, word]) => (
    <MenuItem key={key} icon="clock" data-testid={`action-line-${key}`} onClick={() => onOpen(outcome)} data-wrap-name="">
      {label(key, word)}
    </MenuItem>
  ))
  return (
    <div data-hud="action-lines" role="group" aria-label={t('hud.actions.label')}
      style={{ marginTop: 14, display: 'flex', flexDirection: 'column', gap: 4, alignItems: 'flex-start', pointerEvents: 'auto' }}>
      {shown.map(([key, outcome, word]) => (
        <button key={key} type="button" className="hud-tile" data-testid={`action-line-${key}`} data-count={got[key]}
          onClick={() => onOpen && onOpen(outcome)}
          style={{ '--hud-tile-bg': 'transparent', '--hud-tile-border': 'transparent', '--hud-tile-hover-border': ah('cyan', '88'),
            '--hud-tile-hover-bg': ah('cyan', '1a'), minHeight: 40, maxWidth: '100%', padding: '5px 10px', borderRadius: 8, cursor: 'pointer', textAlign: 'start',
            fontSize: 11.5, letterSpacing: '0.04em', fontFamily: 'var(--font-ui)', color: 'var(--k-hud-text)', lineHeight: 1.3 }}>
          {label(key, word)}
        </button>
      ))}
    </div>
  )
}
