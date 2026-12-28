// Recent requests and Every charge share one paged, live ledger.
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, DocumentLink, Hint, Chip, Button, Cluster, Table, TableRow, MenuFold, KeyValue, Stack, Text } from '@kalmex/ui/react'
import { refusalOf } from '../backend/refusal.js'
import { Refusal } from '../ui/pieces.jsx'
import { modelName } from './modelsClient.js'
import { featureKey } from './operationsClient.js'
import { cost, total } from './usageCost.js'
import { formatDateTime } from '../../lib/format.js'
import { chatHref } from '../../lib/chatOutcome.js'
import { useLive } from '../../live/useLive.js'

// A new charge can shift the page boundary while someone presses More.
const uniqueCharges = rows => [...new Map(rows.map(row => [row.id, row])).values()]

export function RequestLog({ client, currency, period, timeZone, privateSpend, onOpenChat }) {
  const { t } = useTranslation()
  const [rows, setRows] = useState(null)
  const [next, setNext] = useState(null)
  const [loading, setLoading] = useState(false)
  const [problem, setProblem] = useState(null)
  const load = useCallback(async (offset = 0) => {
    setLoading(true)
    setProblem(null)
    try {
      const page = await client.charges({ offset, period })
      setRows((list) => (uniqueCharges([...(offset ? list || [] : []), ...(page.charges || [])])))
      setNext(page.next_offset ?? null)
    } catch (e) { setProblem(refusalOf(t, e, 'ws.ops.loadFailed', { codes: { role_required: 'ws.ops.notAllowed' } })); setRows((list) => list || []) }
    finally { setLoading(false) }
  }, [client, period, t])
  useEffect(() => { load(0) }, [load])
  const shown = useRef(0)
  shown.current = rows ? rows.length : 0
  const reread = useCallback(async () => {
    try {
      let list = [], offset = 0, more = null
      do {
        const page = await client.charges({ offset, period })
        list = [...list, ...(page.charges || [])]
        more = page.next_offset ?? null
        offset = more
      } while (more !== null && list.length < shown.current)
      setRows(uniqueCharges(list))
      setNext(more)
    } catch { /* the charges shown stay; the next change reads again */ }
  }, [client, period])
  useLive(['costs.charges', 'costs.cap'], reread)
  return (
    <MenuFold id="usage-ledger" icon="clock" title={t('ws.ai.log')}
      note={problem ? <Chip state="failed">{t('ws.bg.status.failed')}</Chip> : rows === null ? t('ws.ai.loading') : null}>
      {rows && !rows.length && !privateSpend && !problem ? <Hint>{t('ws.use.emptyPeriod')}</Hint> : null}
      {rows && rows.length ? (
        <Table cols="minmax(0, 1.4fr) minmax(0, 1fr) auto auto" label={t('ws.use.ledger')}
          head={[t('ws.use.col.what'), t('ws.use.col.when'), t('ws.use.col.basis'), t('ws.use.col.cost')]}>
          {rows.map((c) => {
            const open = c.status === 'reserved'
            const go = c.message && onOpenChat ? () => onOpenChat(c.message.chat, c.message.request) : undefined
            return (
              <TableRow key={c.id} data-charge={c.id} data-request={c.id} onClick={go}>
                <Stack data-wrap="true"><span>{t(`ws.use.feature.${featureKey(c.feature)}`)}</span>{c.model ? <Hint><Data of="business">{modelName(c.model)}</Data></Hint> : null}
                  {go ? <DocumentLink href={chatHref(c.message.chat, c.message.request)} data-testid="usage-open-chat"
                    onClick={e => { e.preventDefault(); go() }}>{t('ws.actions.openMessage')}</DocumentLink> : null}</Stack>
                <Hint><Data of="business">{formatDateTime(c.reserved_at, { timeZone })}</Data></Hint>
                <Hint>{open ? t('ws.use.open') : t(c.basis === 'measured' ? 'ws.use.measured' : 'ws.use.estimated')}</Hint>
                <Text><Data of="business">{cost(open ? c.estimate_usd : c.cost_usd, currency)}</Data></Text>
              </TableRow>
            )
          })}
        </Table>
      ) : null}
      {privateSpend > 0 ? <KeyValue label={t('ws.use.privateCharges')}><Data of="business">{total(privateSpend, currency)}</Data></KeyValue> : null}
      {next !== null ? <Cluster><Button variant="ghost" disabled={loading} onClick={() => load(next)}>{t('ws.bg.more')}</Button></Cluster> : null}
      <Refusal value={problem} />
    </MenuFold>
  )
}
