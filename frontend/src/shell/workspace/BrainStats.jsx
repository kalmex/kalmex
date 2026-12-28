// B5: aggregate figures only, through the person's workspace client.
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, Window, Choice, Note, Table, TableRow, Segments, Segment } from '@kalmex/ui/react'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { STATS as schema, figureText, targetState, statsRange } from './brainStatsKeys.js'

export default function BrainStats({ view, onBack, onClose }) {
  const { t, i18n } = useTranslation()
  const { backend, workspace } = useWorkspace()
  const [days, setDays] = useState(7)
  const [outcome, setOutcome] = useState('all')
  const [result, setResult] = useState(null)
  const [state, setState] = useState('loading')
  const [forbidden, setForbidden] = useState(false)
  const zone = view?.settings?.timezone || view?.timezone
  const range = statsRange(days, zone)
  useEffect(() => {
    let active = true
    setState('loading'); setResult(null); setForbidden(false)
    if (!view?.can_change) { setForbidden(true); setState('error'); return undefined }
    backend.request(`/brain/v2/stats?from=${range.from}&to=${range.to}`).then(async (response) => {
      if (!response.ok) throw Object.assign(new Error(), { status: response.status })
      const body = await response.json()
      if (active) {
        setResult(body)
        setState(body.rows.some((row) => row.day === null && row.outcome === 'all' && row.count > 0) ? 'data' : 'empty')
      }
    }).catch((error) => {
      if (active) { setForbidden(error.status === 403); setState('error') }
    })
    return () => { active = false }
  }, [backend, workspace?.id, view?.can_change, range.from, range.to])
  const words = (key) => t(`ws.settings.stats.${key}`)
  const number = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 6 })
  const cell = (row, key) => figureText(row, key, words, (value) => number.format(value))
  const current = result?.rows.find((row) => row.flow === 'new' && row.day === null && row.outcome === outcome)
  const old = result?.rows.find((row) => row.flow === 'old' && row.day === null && row.outcome === 'all')
  const daily = result?.rows.filter((row) => row.flow === 'new' && row.day !== null && row.outcome === outcome) || []
  const oldKeys = ['count', 'first_words_ms_p50', 'first_words_ms_p90', 'complete_ms_p50', 'complete_ms_p90', 'failed_share', 'usd_total', 'usd_mean']
  return <Window id="brain-stats" title={t('ws.settings.cat.speed')} onBack={onBack} onClose={onClose}>
    <div data-testid="brain-stats" data-state={state}>
      <Segments>{[1, 7, 30].map((n) => <Segment key={n} data-testid={`brain-stats-range-${n}`} on={days === n} onFocus={(event) => { if (event.currentTarget.matches(':focus-visible')) event.currentTarget.scrollIntoView({ block: 'center', inline: 'nearest' }) }} onClick={() => setDays(n)}>{words(`range.${n}`)}</Segment>)}</Segments>
      <Choice label={words('outcome')} value={outcome} options={schema.outcomes.map((value) => ({ value, label: words(`outcome.${value}`) }))} onChange={setOutcome} />
      {state === 'loading' ? <Note>{words('loading')}</Note> : null}
      {state === 'error' ? <Note>{words(forbidden ? 'forbidden' : 'error')}</Note> : null}
      {state === 'empty' ? <Note>{words('noData')}</Note> : null}
      {result ? <>
        <div role="region" aria-label={words('figures')} tabIndex={0} className="k-markdown__table">
        <Table stack={false} data-testid="brain-stats-table" cols="minmax(8rem, 1.6fr) minmax(max-content, .6fr) repeat(2, minmax(6rem, 1fr))" label={words('figures')} head={['figure', 'target', 'current', 'old'].map(words)}>
          {schema.keys.map((key) => {
            const target = schema.targets[key]
            const status = targetState(current?.[key], target)
            return <TableRow key={key} data-testid={`brain-stats-row-${key}`}>
              <span data-wrap>{words(`key.${key}`)}</span>
              <span data-target={target ? status : undefined} className={target && status ? status === 'met' ? 'k-label--ok' : 'k-label--bad' : 'k-hint'}>{target ? <Data of="business">{number.format(target)}</Data> : ''}</span>
              <span data-wrap>{cell(current, key)}</span><span data-wrap>{oldKeys.includes(key) ? cell(old, key) : ''}</span>
            </TableRow>
          })}
        </Table>
        </div>
        <div role="region" aria-label={words('days')} tabIndex={0} className="k-markdown__table">
        <Table stack={false} data-testid="brain-stats-days" cols="repeat(6, minmax(7rem, 1fr))" label={words('days')} head={['day', 'key.count', 'key.first_words_ms_p50', 'key.first_words_ms_p90', 'key.complete_ms_p90', 'key.usd_mean'].map(words)}>
          {daily.map((row) => <TableRow key={row.day} data-testid={`brain-stats-day-${row.day}`}>
            <span><Data of="business">{row.day}</Data></span>{['count', 'first_words_ms_p50', 'first_words_ms_p90', 'complete_ms_p90', 'usd_mean'].map((key) => <span key={key}>{cell(row, key)}</span>)}
          </TableRow>)}
        </Table>
        </div>
      </> : null}
    </div>
  </Window>
}
