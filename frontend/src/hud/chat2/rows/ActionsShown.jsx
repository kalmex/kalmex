// The actions an answer looked at, under its words: the same lines as the Action log window, read again whenever they are
// drawn. The answer's note holds which rows, never their words, so what was forgotten or changed since is told as it is now.
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Button, Hint, Stack } from '@kalmex/ui/react'
import { useLive } from '../../../live/useLive.js'
import { ActionRecord } from '../../../shell/workspace/ActionRecord.jsx'
import { usePlaces } from '../../../shell/places/Places.jsx'
import { refusalOf } from '../../../shell/backend/refusal.js'
import { Refusal } from '../../../shell/ui/refusal.jsx'
import { createActionLogClient } from '../../../shell/workspace/actionLogClient.js'

export const actionsShownOf = notes => (notes || []).find(n => n?.key === 'actions.shown' && Array.isArray(n.rows) && n.rows.length) || null

export function ActionsShown({ note, backend, onOpenChat, t }) {
  const client = useMemo(() => createActionLogClient({ backend }), [backend])
  const [lines, setLines] = useState(null)
  const [problem, setProblem] = useState(null)
  const keys = note.rows.join()
  const load = useCallback(() => client.rows(keys.split(',')).then(page => { setLines(page.rows); setProblem(null) },
    error => setProblem(error || new Error())), [client, keys])
  useEffect(() => { load() }, [load])
  useLive(['actions.done', 'actions.waiting', 'work.items', 'team.members'], load, () => setLines(null))
  const { open } = usePlaces()
  return <Stack data-testid="chat2-actions-shown">
    {lines?.length ? <ActionRecord lines={lines} backend={backend} onOpenChat={onOpenChat} label={t('ws.actions.titleShort')} />
      : problem ? <Refusal value={refusalOf(t, problem, 'ws.ops.loadFailed')} /> : <Hint>{t(lines ? 'ws.actions.noneLeft' : 'ws.actions.loading')}</Hint>}
    {note.more > 0 ? <div><Button compact variant="ghost" data-testid="chat2-actions-more" onClick={() => open('actions')}>{t('ws.actions.moreInLog', { count: note.more })}</Button></div> : null}
  </Stack>
}
