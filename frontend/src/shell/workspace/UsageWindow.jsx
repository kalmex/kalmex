// Usage and spending stays current by itself: a charge reserved or settled anywhere in the business,
// on any device, reads the totals and the charges shown again (useLive, `costs.charges`), and so does a change of the
// monthly cap (`costs.cap`, S18 - REGISTRY-SLICE-2), quietly: what is shown stays until the new figures come.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DoneLight, Data, Window, Hint, Menu, MenuFold, SectionHead, KeyValue, Chip, Choice, FormRow, Table, TableRow, Button, Cluster, Text } from '@kalmex/ui/react'
import { UsageBusinesses, UsagePeriod } from './UsagePeriod.jsx'
import { WORKSPACE_HEADER } from '../../lib/backendRequest.js'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { refusalOf } from '../backend/refusal.js'
import { Refusal } from '../ui/pieces.jsx'
import { canManage } from '../../components/account/roles.js'
import { RequestLog } from './RequestLog.jsx'
import { createOperationsClient, capChoices, featureTotals } from './operationsClient.js'
import { cost, total } from './usageCost.js'
import { useLive } from '../../live/useLive.js'
import { usePlaces, usePlaceState } from '../places/Places.jsx'

function Cap({ usage, currency, admin, onSaved, client }) {
  const { t } = useTranslation()
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState(false)
  const [problem, setProblem] = useState(null)
  const cap = Number(usage.cap_usd) || 0
  // the cap is written one way everywhere: the month line, this list and a member's view
  const options = capChoices(cap).map((v) => ({ value: v, label: total(v, currency) }))
  async function choose(v) {
    setBusy(true); setSaved(false); setProblem(null)
    try { const got = await client.saveCap(v); onSaved(got && got.usage); setSaved(true) }
    catch (e) { setProblem(refusalOf(t, e, 'ws.ops.saveFailed', { codes: { role_required: 'ws.ops.notAllowed' } })) }
    finally { setBusy(false) }
  }
  return (
    <div role="region" aria-label={t('ws.use.cap')}>
      {admin ? (
        <FormRow label={t('ws.use.cap')} note={t('ws.use.capNote')}>
          <Choice label={t('ws.use.cap')} value={cap} options={options} disabled={busy} onChange={choose} data-testid="usage-cap" />
        </FormRow>
      ) : (
        <FormRow label={t('ws.use.cap')} note={t('ws.use.capAdminOnly')}>
          <Text><Data of="business">{total(cap, currency)}</Data></Text>
        </FormRow>
      )}
      {saved ? <DoneLight>{t('ws.use.capSaved')}</DoneLight> : null}
      <Refusal value={problem} />
    </div>
  )
}

const THIS_MONTH = { period: 'this_month' }

/** `part`: nothing for the open business, 'all' for every business, 'of' with `id` for one of those. Each has its own
 *  period, begun with the one it was opened from. */
export function UsageWindow({ part, id, onOpenChat }) {
  const { t } = useTranslation()
  const { workspace, workspaces, backend } = useWorkspace()
  const { open, onBack, onClose } = usePlaces()
  const [period, setPeriod] = usePlaceState('period', THIS_MONTH)
  const [name] = usePlaceState('name', '')
  const all = part === 'all'
  const selected = useMemo(() => part === 'of' ? { id, name: workspaces?.find((w) => w.id === id)?.name || name, role: 'admin' } : null,
    [part, id, name, workspaces])
  const target = selected || workspace
  const scoped = useMemo(() => selected ? {
    request: (path, init) => backend.request(path, {
      ...init, workspace: false, headers: { ...init?.headers, [WORKSPACE_HEADER]: selected.id }
    })
  } : backend, [backend, selected])
  const ops = useMemo(() => createOperationsClient({ backend: scoped }), [scoped])
  const account = useMemo(() => createOperationsClient({ backend }), [backend])
  const [result, setResult] = useState(null)
  const request = useMemo(() => ({ all, period, account, ops, id: target?.id }),
    [all, period, account, ops, target?.id])
  useEffect(() => {
    let active = true
    const call = all ? account.allUsage(period) : ops.usage(period)
    call.then((data) => { if (active) setResult({ request, data }) })
      .catch((error) => { if (active) setResult({ request, error }) })
    return () => { active = false }
  }, [request, all, account, ops, period])
  const asked = useRef(request)
  asked.current = request
  const reread = useCallback(async () => {
    try {
      const data = await (all ? account.allUsage(period) : ops.usage(period))
      if (asked.current === request) setResult({ request, data })
    } catch { /* the figures shown stay; the next change reads again */ }
  }, [request, all, account, ops, period])
  useLive(['costs.charges', 'costs.cap'], reread)
  if (!workspace) return null
  const usage = result?.request === request ? result.data : null
  const error = result?.request === request ? result.error : null
  // the period's own lines for its codes (and a refused custom range), the all-businesses total's own lines
  const problem = error ? refusalOf(t, error, 'ws.ops.loadFailed', {
    codes: all ? { usage_range_year: 'ws.use.usage_range_year', usage_range_dates: 'ws.use.usage_range_dates',
      usage_total_second_step: 'ws.use.totalSecondStep', usage_total_second_step_setup: 'ws.use.totalSecondStepSetup' }
      : { usage_range_year: 'ws.use.usage_range_year', usage_range_dates: 'ws.use.usage_range_dates' },
    status: period.period === 'custom' ? { 403: 'ws.ops.notAllowed', 422: 'ws.use.usage_range_dates' } : { 403: 'ws.ops.notAllowed' },
  }) : null
  const month = usage?.current_month
  const currency = usage?.cost_currency || ''
  const spent = Number(usage?.spent_usd) || 0
  const monthSpent = Number(month?.spent_usd) || 0
  const reserved = Number(month?.reserved_usd) || 0
  const cap = Number(month?.cap_usd) || 0
  const mine = usage?.scope === 'member'
  const reached = month?.cap_reached === true
  const near = !mine && !reached && cap > 0 && (monthSpent + reserved) / cap >= 0.9
  const canViewAll = selected || canManage(workspace.role) || workspaces?.some((w) => canManage(w.role))
  const state = reached ? <Chip state="failed">{t('ws.use.capReachedChip')}</Chip> : near ? <Chip state="needs">{t('ws.use.capNearChip')}</Chip> : null
  const title = t(all ? 'ws.use.all' : 'ws.use.titleShort')
  return (
    <div data-testid="usage-window">
      <Window id="usage" title={all || selected ? title : t('ws.use.title', { name: target.name })} short={title} onBack={onBack} onClose={onClose}>
        {selected && !all ? <SectionHead title={<Data of="business">{selected.name}</Data>} /> : null}
        <UsagePeriod value={period} onChange={setPeriod} />
        {canViewAll && !all ? <Cluster><Button variant="ghost" onClick={() => open('usage:all', { period })}>
          {t('ws.use.all')}
        </Button></Cluster> : null}
        {problem ? <Refusal value={problem} /> : !usage ? <Hint role="status">{t('ws.ai.loading')}</Hint> : null}
        {all ? <UsageBusinesses usage={usage} onBusiness={(business) => open(`usage:of:${business.id}`, { period, name: business.name })} /> : (
          <>
            {usage && (mine || !month || period.period !== 'this_month') ? <KeyValue label={t(mine ? 'ws.use.spentMineLabel' : 'ws.use.spentLabel')}><Data of="business">{total(spent, currency)}</Data></KeyValue> : null}
            {month ? <div role="region" aria-label={t('ws.use.currentCap')}>
              {state}
              {!mine ? <KeyValue label={t('ws.use.month')}>
                {t('ws.use.spent', { spent: total(monthSpent, currency), cap: total(cap, currency) })}
              </KeyValue> : null}
              {!mine && reserved > 0 ? <Hint>{t('ws.use.reserved', { reserved: total(reserved, currency) })}</Hint> : null}
              {reached ? <Hint>{t('ws.use.capReached')}</Hint> : null}
              <Cap usage={month} currency={currency} admin={!mine && canManage(target.role)} client={ops}
                onSaved={(next) => setResult((previous) => previous?.request === request && next
                  ? { request, data: { ...previous.data, current_month: next } } : previous)} />
            </div> : null}
            {usage ? (
              <Menu label={t('ws.use.titleShort')}>
                <MenuFold id="usage-features" icon="models" title={t('ws.use.byFeature')}>
                  {(usage.by_feature || []).length ? (
                    <Table cols="minmax(0, 1fr) auto auto" stack={false} label={t('ws.use.byFeature')}>
                      {featureTotals(usage.by_feature).map((f) => (
                        <TableRow key={f.key} data-feature={f.key}>
                          <span data-wrap="true">{t(`ws.use.feature.${f.key}`)}</span>
                          <Hint>{t('ws.use.calls', { count: Number(f.calls) || 0 })}</Hint>
                          <Text><Data of="business">{cost(f.cost_usd, currency)}</Data></Text>
                        </TableRow>
                      ))}
                    </Table>
                  ) : <Hint>{t('ws.use.emptyPeriod')}</Hint>}
                </MenuFold>
                <RequestLog key={JSON.stringify([target.id, period])} client={ops} currency={currency} period={period} timeZone={usage.timezone}
                  privateSpend={Number(usage.private_spent_usd) || 0} onOpenChat={selected ? undefined : onOpenChat} />
              </Menu>
            ) : null}
          </>
        )}
      </Window>
    </div>
  )
}
