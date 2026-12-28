import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, Window, WindowFoot, Stack, Text, Button, DoneLight, KeyValue, QuietButton, Table, TableRow, Chip } from '@kalmex/ui/react'
import { allGreen, loadSystemCheck } from './systemCheck.js'
import { reasonRefusal } from '../../shell/workspace/connectionsClient.js'
import { usePlaceState } from '../../shell/places/Places.jsx'
import { RefusalText } from '../../shell/ui/refusal.jsx'

function statusText(t, row) {
  if (row.backupInvalid || row.reasons?.length) return t('reference.status.failed')
  if (row.key === 'spending' && row.state === 'fail') return t('ws.use.capReachedChip')
  return t(`check.state.${row.state}`)
}

export default function SystemCheckWindow({ backend, initialRows, onShown, onClose, onBack, onFix }) {
  const { t } = useTranslation()
  const [seen, setRows] = usePlaceState('rows', null)       // Back from a repair finds the rows, and they are checked again
  const rows = seen || initialRows
  const [checking, setChecking] = useState(false)
  const [answer, setAnswer] = useState('')     // what the last press of "Check again" found, said beside the button
  const shownRows = useRef(rows)
  const active = useRef(null)
  const runCheck = useCallback(async () => {
    active.current?.abort()
    const controller = new AbortController()
    active.current = controller
    setChecking(true); setAnswer('')
    const result = await loadSystemCheck(backend, { signal: controller.signal })
    if (active.current !== controller) return
    active.current = null
    setChecking(false)
    const before = shownRows.current
    if (before) setAnswer(JSON.stringify(before) === JSON.stringify(result) ? 'same' : 'changed')
    shownRows.current = result
    setRows(result)
  }, [backend, setRows])
  useEffect(() => {
    if (seen || !initialRows) runCheck()
    return () => {
      const request = active.current
      active.current = null
      request?.abort()
    }
  }, [runCheck, initialRows]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!onShown) return undefined
    // Give the mounted window a paint before consuming its recorded result.
    let frame = requestAnimationFrame(() => { frame = requestAnimationFrame(onShown) })
    return () => cancelAnimationFrame(frame)
  }, [onShown])
  const leave = action => {
    onShown?.()
    action()
  }
  // each line is its own literal t() call, so the catalog check sees every key the window uses
  const summary = checking || !rows ? t('check.running')
    : allGreen(rows) ? t('check.clear')
      : rows.some(row => row.state === 'fail')
        ? t('check.attention') : t('check.pending')
  return <Window id="system-check" title={t('check.title')} onClose={() => leave(onClose)}
    onBack={onBack && (() => leave(onBack))} data-testid="system-check">
    <Stack>
      {!allGreen(rows) || checking ? <Text role="status">{summary}</Text> : null}
      <Table cols="minmax(0, 1fr) auto" stack={false}>
      {/* the extras nobody switched on are no fault and get no line; the chat can still tell them*/}
      {rows?.filter(row => row.state !== 'off').map(row => {
        const provider = row.provider && t(`check.provider.${row.provider}`, { lng: 'en' })
        const own = (provider ? t(row.lastKnown ? 'check.lastKey' : 'check.key', { provider }) : t(`check.line.${row.key}`))
        const label = row.words ? <Data of="business">{row.words}</Data> : own
        return <TableRow key={row.key} data-system-row={row.state}>{[<Stack key="is" data-wrap="true">
        <KeyValue label={label}><Chip state={row.state === 'pass' ? 'done' : row.state === 'fail' ? 'failed' : 'info'}>{statusText(t, row)}</Chip></KeyValue>
        {row.backupInvalid ? <Text>{t('check.reason.backupInvalid')}</Text> : null}
        {row.ownerLook ? <Text>{t('check.reason.ownerLook')}</Text> : null}
        {row.providers?.length ? <Text>{row.providers.map(p => (
          p === 'google' || p === 'apple' ? t(`sec.methods.${p}`, { lng: 'en' }) : t(`check.provider.${p}`, { lng: 'en' })
        )).join(', ')}</Text> : null}
        {row.reasons?.map(code => <Text key={code}><RefusalText value={reasonRefusal(t, code)} /></Text>)}
        {row.balance !== null && row.balance !== undefined ? <Text>{t('check.balance', { count: row.balance })}</Text> : null}
        {row.days !== null && row.days !== undefined ? <Text>{t('check.days', { count: row.days })}</Text> : null}
        </Stack>, row.state === 'fail' && <Button key="fix" onClick={() => leave(() => onFix(row.fix))} aria-label={t('check.fixLabel', { item: row.words || own })}>{t('check.fix')}</Button>]
          .filter(Boolean)}
      </TableRow>})}
      </Table>
      {answer && !checking ? <Text role="status">{answer === 'same' ? t('check.same') : t('check.changed')}</Text> : null}
      {allGreen(rows) && !checking ? <DoneLight>{summary}</DoneLight> : null}
      <WindowFoot plain away={rows ? <QuietButton disabled={checking} aria-busy={checking ? 'true' : undefined} onClick={runCheck}>{t('check.retry')}</QuietButton> : null}>
        <Button variant="main" onClick={() => leave(onClose)}>{t('check.done')}</Button>
      </WindowFoot>
    </Stack>
  </Window>
}
