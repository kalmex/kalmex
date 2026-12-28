import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, Button, Choice, Cluster, Field, FormRow, KeyValue, Menu, MenuItem, Note, Stack } from '@kalmex/ui/react'
import { formatDate } from '../../lib/format.js'
import { total } from './usageCost.js'
import { refusal } from '../backend/refusal.js'
import { Refusal } from '../ui/pieces.jsx'

const periods = ['today', 'yesterday', 'last_7_days', 'this_month', 'last_month', 'this_year', 'custom']

function validDate(value) {
  if (!/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(value)) return false
  const date = new Date(value + 'T00:00:00Z')
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
}

export function UsagePeriod({ value, onChange }) {
  const { t } = useTranslation()
  const [custom, setCustom] = useState(value.period === 'custom')
  const [start, setStart] = useState(value.start || '')
  const [end, setEnd] = useState(value.end || '')
  const [badDates, setBadDates] = useState(false)
  function apply() {
    if (!validDate(start) || !validDate(end) || end < start) {
      setBadDates(true)
      return
    }
    setBadDates(false)
    onChange({ period: 'custom', start, end })
  }
  function choose(period) {
    setBadDates(false)
    setCustom(period === 'custom')
    if (period !== 'custom') onChange({ period })
  }
  return (
    <Stack>
      <Choice label={t('ws.use.period')} value={custom ? 'custom' : value.period}
        options={periods.map((period) => ({ value: period, label: t(`ws.use.period.${period}`) }))} onChange={choose} />
      {custom ? (
        <Stack>
          <FormRow label={t('ws.use.start')}>
            <Field label={t('ws.use.start')} type="text" placeholder={t('ws.use.dateFormat')} value={start} onChange={(e) => { setStart(e.target.value); setBadDates(false) }} />
          </FormRow>
          <FormRow label={t('ws.use.end')}>
            <Field label={t('ws.use.end')} type="text" placeholder={t('ws.use.dateFormat')} value={end} onChange={(e) => { setEnd(e.target.value); setBadDates(false) }} />
          </FormRow>
          <Cluster><Button disabled={!start || !end} onClick={apply}>
            {t('ws.use.apply')}
          </Button></Cluster>
          {badDates ? <Refusal value={refusal(t, 'ws.use.usage_range_dates')} /> : null}
        </Stack>
      ) : null}
      {value.period === 'custom' ? <Note>{t('ws.use.range', { start: formatDate(value.start), end: formatDate(value.end) })}</Note> : null}
    </Stack>
  )
}

export function UsageBusinesses({ usage, onBusiness }) {
  const { t } = useTranslation()
  if (!usage) return null
  const currency = usage.cost_currency
  return (
    <Stack>
      <KeyValue label={t('ws.use.total')}><Data of="business">{total(usage.spent_usd, currency)}</Data></KeyValue>
      {usage.mixed_zones ? <Note>{t('ws.use.mixedZones')}</Note> : null}
      {usage.businesses.length ? (
        <Menu label={t('ws.use.all')}>
          {usage.businesses.map((business) => (
            <MenuItem key={business.id} data-wrap-name note={<Data of="business">{total(business.spent_usd, currency)}</Data>}
              onClick={() => onBusiness(business)}><Data of="business">{business.name}</Data></MenuItem>
          ))}
        </Menu>
      ) : <Note>{t('ws.use.noBusinesses')}</Note>}
    </Stack>
  )
}
