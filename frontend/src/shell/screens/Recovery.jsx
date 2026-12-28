import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { usePlaces } from '../places/Places.jsx'
import { Data, WindowLayer, Window, Panel, Stack, Text, Note, Button, Cluster, Table, TableRow } from '@kalmex/ui/react'
import { useWorkspace } from '../workspace/WorkspaceProvider.jsx'
import { useFlag } from '../../hooks/useFlag.js'

export default function Recovery() {
  const { t } = useTranslation()
  const { onBack, onClose } = usePlaces()
  const { backend, workspace, formats } = useWorkspace()
  const recovery = useFlag('soft_delete')
  const [trash, setTrash] = useState(null)
  const [saved, setSaved] = useState(false), [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const enabled = recovery.on
  const load = useCallback(async () => {
    setFailed(false)
    try {
      if (recovery.on) setTrash(await backend.json('/recovery/items'))
    } catch { setFailed(true) }
  }, [backend, recovery.on, workspace.id])
  useEffect(() => { setTrash(null); setSaved(false); load() }, [load])
  async function restore(kind, id) {
    setBusy(true); setFailed(false); setSaved(false)
    try { await backend.json(`/recovery/${kind}/${id}/restore`, { method: 'POST' }); await load(); setSaved(true) }
    catch { setFailed(true) } finally { setBusy(false) }
  }
  return <WindowLayer>
    <Window id="recovery" title={t('ws.recovery.tab.recovery')}
      onBack={onBack} onClose={onClose}>
    <Stack>
      <Cluster><Button variant="ghost" vanish={false} disabled={busy} onClick={load}>{t('ws.recovery.refresh')}</Button></Cluster>
      {failed ? <Note>{t('ws.recovery.failed')}</Note> : null}
      {saved ? <Note>{t('ws.recovery.saved')}</Note> : null}
      {!enabled ? <Note>{t('ws.recovery.unavailable')}</Note> : <Panel>
          <Text>{t('ws.recovery.retention')}</Text>
          {trash && (trash.documents.length || trash.loops.length) ? <Table cols="minmax(0, 2fr) minmax(0, 1fr) minmax(0, 1.4fr) minmax(0, 1fr) auto" label={t('ws.recovery.deleted')}
            head={['item', 'type', 'deletedAt', 'deletedBy', 'action'].map((key) => t(`ws.recovery.${key}`))}>
            {['documents', 'loops'].flatMap((kind) => (trash?.[kind] || []).map((item) => <TableRow key={item.id}>
              <span data-wrap>{item.name ? <Data of="business">{item.name}</Data> : kind === 'documents' ? '' : t(`ws.recovery.loop.${item.loop_key}`, { defaultValue: t('ws.recovery.loop.unknown') })}</span>
              <span data-wrap>{t(`ws.recovery.type.${kind}`)}</span>
              <span data-wrap><Data of="business">{formats.date(item.deleted_at)}</Data></span>
              <span data-wrap>{t('ws.recovery.notRecorded')}</span>
              <Button disabled={busy} onClick={() => restore(kind, item.id)}>{t('ws.recovery.restore')}</Button>
            </TableRow>))}
          </Table> : trash && !failed ? <Note>{t('ws.recovery.empty')}</Note> : null}
      </Panel>}
    </Stack>
    </Window>
  </WindowLayer>
}
