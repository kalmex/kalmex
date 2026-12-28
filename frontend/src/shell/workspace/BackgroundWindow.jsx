// Background work of the open business, as a kit window opened from Businesses
// (round 5 of S14 replaced S11's old dialog): its quiet hours, its work (the one list of work the Work window shows
// too: hud/work/WorkItems.jsx on the registry's one read of work, work.items, S18 - REGISTRY-SLICE-2; each row with
// its title, its recorded state, Stop where the record allows it and its chat link, `onOpenChat`, S18 -
// BACKGROUND-WORK-JOB-ROWS), the messages held during quiet hours, and its schedules (each one's last run is the old
// worker's own record of its schedule, GET /background/schedules: not a list of work). Back and
// the X stay in the window's title bar. Every call goes through the shell's backend client (the signed-in
// person and the open business). Kit parts only; every word from the translation files, every time in the
// business's time zone (lib/format.js). Owners and admins change the quiet hours: chosen from lists and saved at
// once ("Saved"); the backend checks the role again.
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DoneLight, Data, Window, Hint, Chip, Menu, MenuFold, FormRow, Choice, Stack, Table, TableRow, Text } from '@kalmex/ui/react'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { refusalOf } from '../backend/refusal.js'
import { Refusal } from '../ui/pieces.jsx'
import { canManage } from '../../components/account/roles.js'
import { createOperationsClient, halfHours } from './operationsClient.js'
import { formatDateTime } from '../../lib/format.js'
import { WorkItems } from '../../hud/work/WorkItems.jsx'

// the last run of a schedule of the old worker (GET /background/schedules): its status words
const STATUSES = ['completed', 'failed', 'working', 'waiting', 'paused', 'cancelled', 'waiting_for_information',
  'waiting_for_approval']
const HELD = ['held', 'sent', 'failed', 'sending', 'cancelled']
const CHANNELS = ['email', 'telegram', 'owner_telegram', 'owner_push', 'whatsapp', 'sms', 'push']
const channelText = (t, c) => t(`ws.bg.channelName.${CHANNELS.includes(c) ? c : 'other'}`)

const statusText = (t, s) => t(`ws.bg.status.${STATUSES.includes(s) ? s : 'waiting'}`)
const scheduleText = (t, key, what) => t(`ws.bg.schedule.${key}`, { defaultValue: what || String(key).replace(/_/g, ' ') })

function cadence(t, s) {
  if (s.every) return s.every < 3600 ? t('ws.bg.everyMin', { count: Math.round(s.every / 60) }) : t('ws.bg.everyHour', { count: Math.round(s.every / 3600) })
  if (s.window) {
    const span = t('ws.bg.window', { from: `${String(s.window[0]).padStart(2, '0')}:00`, to: `${String(s.window[1]).padStart(2, '0')}:00` })
    return s.weekday === 6 ? t('ws.bg.sundays', { span }) : span
  }
  return t('ws.bg.twice')
}

function QuietHours({ client, admin }) {
  const { t } = useTranslation()
  const [quiet, setQuiet] = useState(null)
  const [problem, setProblem] = useState(null)
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)
  useEffect(() => { client.settings().then(setQuiet).catch((e) => setProblem(refusalOf(t, e, 'ws.ops.loadFailed', { codes: { role_required: 'ws.ops.notAllowed' } }))) }, [client, t])
  const times = useMemo(() => halfHours().map((v) => ({ value: v, label: v })), [])
  const onOff = [{ value: 'on', label: t('ws.bg.quietOn') }, { value: 'off', label: t('ws.bg.quietOff') }]
  async function save(change) {
    const next = { quiet_enabled: quiet.quiet_enabled, quiet_start: quiet.quiet_start, quiet_end: quiet.quiet_end, ...change }
    setBusy(true); setSaved(false); setProblem(null)
    try { setQuiet(await client.saveSettings(next)); setSaved(true) }
    catch (e) { setProblem(refusalOf(t, e, 'ws.ops.saveFailed', { codes: { role_required: 'ws.ops.notAllowed' } })) }
    finally { setBusy(false) }
  }
  // a time the person set earlier that is not on the half hour still shows as itself
  const withValue = (v) => (times.some((o) => o.value === v) ? times : [...times, { value: v, label: v }].sort((a, b) => a.value.localeCompare(b.value)))
  return (
    <MenuFold id="quiet-hours" icon="clock" title={t('ws.bg.quiet')} data-testid="quiet-hours"
      note={problem ? <Chip state="failed">{t('ws.bg.status.failed')}</Chip> : !quiet ? t('ws.ai.loading')
        : quiet.quiet_now ? <Chip state="paused">{t('ws.bg.quietNowChip')}</Chip>
          : quiet.quiet_enabled ? t('ws.bg.window', { from: quiet.quiet_start, to: quiet.quiet_end }) : t('ws.bg.quietOff')}>
      {quiet ? (
        <>
          <Hint>{t('ws.bg.quietExplain')}</Hint>
          <Hint>{t('ws.businessClock', { time: formatDateTime(new Date()) })}</Hint>
          {quiet.quiet_now && quiet.quiet_until ? <Hint>{t('ws.bg.quietUntil', { when: formatDateTime(quiet.quiet_until) })}</Hint> : null}
          {admin ? (
            <>
              <FormRow label={t('ws.bg.holdMessages')}>
                <Choice label={t('ws.bg.quiet')} value={quiet.quiet_enabled ? 'on' : 'off'} options={onOff} disabled={busy}
                  onChange={(v) => save({ quiet_enabled: v === 'on' })} data-testid="quiet-on" />
              </FormRow>
              <FormRow label={t('ws.bg.quietFrom')}>
                <Choice label={t('ws.bg.quietFrom')} value={quiet.quiet_start} options={withValue(quiet.quiet_start)} disabled={busy || !quiet.quiet_enabled}
                  roll onChange={(v) => save({ quiet_start: v })} data-testid="quiet-from" />
              </FormRow>
              <FormRow label={t('ws.bg.quietUntilLabel')}>
                <Choice label={t('ws.bg.quietUntilLabel')} value={quiet.quiet_end} options={withValue(quiet.quiet_end)} disabled={busy || !quiet.quiet_enabled}
                  roll onChange={(v) => save({ quiet_end: v })} data-testid="quiet-until" />
              </FormRow>
              {saved ? <DoneLight>{t('ws.settings.savedShort')}</DoneLight> : null}
            </>
          ) : (
            <>
              <Text>{quiet.quiet_enabled ? t('ws.bg.window', { from: quiet.quiet_start, to: quiet.quiet_end }) : t('ws.bg.quietOff')}</Text>
              <Hint>{t('ws.bg.quietAdminOnly')}</Hint>
            </>
          )}
        </>
      ) : null}
      <Refusal value={problem} />
    </MenuFold>
  )
}

function listStatus(t, items, problem, failed, more = false) {
  if (problem || items?.some(failed)) return <Chip state="failed">{t('ws.bg.status.failed')}</Chip>
  return items ? (more ? t('ws.bg.atLeast', { count: items.length }) : String(items.length)) : t('ws.ai.loading')
}

function Held({ client }) {
  const [more, setMore] = useState(false)
  const { t } = useTranslation()
  const [items, setItems] = useState(null)
  const [problem, setProblem] = useState(null)
  useEffect(() => { client.held().then((p) => { setItems(p.messages || []); setMore(p.next_offset != null) }).catch((e) => { setProblem(refusalOf(t, e, 'ws.ops.loadFailed', { codes: { role_required: 'ws.ops.notAllowed' } })); setItems([]) }) }, [client, t])
  return (
    <MenuFold id="held-messages" icon="mail" title={t('ws.bg.held')} note={listStatus(t, items, problem, m => m.status === 'failed', more)}>
      {items && !items.length && !problem ? <Hint>{t('ws.bg.heldNone')}</Hint> : null}
      {items && items.length ? (
        <Table cols="minmax(0, 1.6fr) auto" label={t('ws.bg.held')}>
          {items.map((m) => {
            const status = HELD.includes(m.status) ? m.status : 'held'
            return (
              <TableRow key={m.id}>
                <span data-wrap="true">{m.preview ? <Data of="model">{m.preview}</Data> : t('ws.bg.channel', { channel: channelText(t, m.channel) })}</span>
                {status === 'failed' ? <Chip state="failed">{t('ws.bg.heldStatus.failed')}</Chip>
                  : <Hint>{t(`ws.bg.heldStatus.${status}`, { when: formatDateTime(status === 'sent' ? m.sent_at : m.release_at) })}</Hint>}
              </TableRow>
            )
          })}
        </Table>
      ) : null}
      <Refusal value={problem} />
    </MenuFold>
  )
}

function Schedules({ client }) {
  const { t } = useTranslation()
  const [items, setItems] = useState(null)
  const [problem, setProblem] = useState(null)
  useEffect(() => { client.schedules().then((p) => setItems(p.schedules || [])).catch((e) => { setProblem(refusalOf(t, e, 'ws.ops.loadFailed', { codes: { role_required: 'ws.ops.notAllowed' } })); setItems([]) }) }, [client, t])
  return (
    <MenuFold id="schedules" icon="tasks" title={t('ws.bg.schedules')} note={listStatus(t, items, problem, s => s.enabled && s.last?.status === 'failed')}>
      {items && !items.length && !problem ? <Hint>{t('ws.bg.noSchedules')}</Hint> : null}
      {items && items.length ? (
        <Table cols="minmax(0, 1fr) auto" stack={false} label={t('ws.bg.schedules')}>
          {items.map((s) => (
            <TableRow key={s.key} dim={!s.enabled}>
              <Stack data-wrap="true"><span>{scheduleText(t, s.key, s.what)}</span>
                <Hint>{s.outbound ? `${cadence(t, s)} · ${t('ws.bg.sends')}` : cadence(t, s)}</Hint></Stack>
              {s.enabled && s.last?.status === 'failed' ? <Chip state="failed">{statusText(t, s.last.status)}</Chip>
                : <Hint>{!s.enabled ? t('ws.bg.scheduleOff') : s.last ? t('ws.bg.scheduleLast', { status: statusText(t, s.last.status) }) : t('ws.bg.scheduleNever')}</Hint>}
            </TableRow>
          ))}
        </Table>
      ) : null}
      <Refusal value={problem} />
    </MenuFold>
  )
}

export function BackgroundWindow({ onClose, onBack, onOpenChat }) {
  const { t } = useTranslation()
  const { workspace, backend } = useWorkspace()
  const client = useMemo(() => createOperationsClient({ backend }), [backend])
  if (!workspace) return null
  return (
    <div data-testid="background-window">
      <Window id="background" title={t('ws.bg.title', { name: workspace.name })} short={t('ws.bg.titleShort')} onBack={onBack} onClose={onClose}>
        <Menu label={t('ws.bg.quiet')}>
          <QuietHours client={client} admin={canManage(workspace.role)} />
        </Menu>
        <WorkItems fold onOpenChat={onOpenChat} />
        <Menu label={t('ws.bg.titleShort')}>
          <Held client={client} />
          <Schedules client={client} />
        </Menu>
      </Window>
    </div>
  )
}
