// Background work of the open business, as a kit window opened from Businesses: its work (the one list of work the Work
// window shows too: hud/work/WorkItems.jsx; each row with its title, its recorded state, Stop where the record allows it
// and its chat link, `onOpenChat`) and its schedules (each one's last run is the worker's own record of it,
// GET /background/schedules: not a list of work). Every call goes through the shell's backend client (the signed-in
// person and the open business). Kit parts only; every word from the words file.
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Window, Hint, Chip, Menu, MenuFold, Stack, Table, TableRow } from '@kalmex/ui/react'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { refusalOf } from '../backend/refusal.js'
import { Refusal } from '../ui/pieces.jsx'
import { createOperationsClient } from './operationsClient.js'
import { WorkItems } from '../../hud/work/WorkItems.jsx'

const statusText = (t, run) => t(`ws.bg.status.${['completed', 'failed', 'working', 'cancelled'].includes(run.status) ? run.status : 'waiting'}`)
const scheduleText = (t, key, what) => t(`ws.bg.schedule.${key}`, { defaultValue: what || String(key).replace(/_/g, ' ') })

function cadence(t, s) {
  if (!s.every) return t('ws.bg.window', { from: `${String(s.window[0]).padStart(2, '0')}:00`, to: `${String(s.window[1]).padStart(2, '0')}:00` })
  return s.every < 3600 ? t('ws.bg.everyMin', { count: Math.round(s.every / 60) }) : t('ws.bg.everyHour', { count: Math.round(s.every / 3600) })
}

function Schedules({ client }) {
  const { t } = useTranslation()
  const [items, setItems] = useState(null)
  const [problem, setProblem] = useState(null)
  useEffect(() => { client.schedules().then((p) => setItems(p.schedules || [])).catch((e) => { setProblem(refusalOf(t, e, 'ws.ops.loadFailed', { codes: { role_required: 'ws.ops.notAllowed' } })); setItems([]) }) }, [client, t])
  const failed = problem || items?.some((s) => s.last?.status === 'failed')
  return (
    <MenuFold id="schedules" icon="tasks" title={t('ws.bg.schedules')}
      note={failed ? <Chip state="failed">{t('ws.bg.status.failed')}</Chip> : items ? String(items.length) : t('ws.ai.loading')}>
      {items && items.length ? (
        <Table cols="minmax(0, 1fr) auto" stack={false} label={t('ws.bg.schedules')}>
          {items.map((s) => (
            <TableRow key={s.key}>
              <Stack data-wrap="true"><span>{scheduleText(t, s.key, s.what)}</span><Hint>{cadence(t, s)}</Hint></Stack>
              {s.last?.status === 'failed' ? <Chip state="failed">{statusText(t, s.last)}</Chip>
                : <Hint>{s.last ? t('ws.bg.scheduleLast', { status: statusText(t, s.last) }) : t('ws.bg.scheduleNever')}</Hint>}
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
        <WorkItems fold onOpenChat={onOpenChat} />
        <Menu label={t('ws.bg.titleShort')}>
          <Schedules client={client} />
        </Menu>
      </Window>
    </div>
  )
}
