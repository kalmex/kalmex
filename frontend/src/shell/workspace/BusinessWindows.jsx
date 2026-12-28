// Business selection, creation, rename and deletion, and the settings of the open business.
import { useFormExit } from './business-profile/useFormExit.jsx'
import { refusal, refusalOf } from '../backend/refusal.js'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { usePlaces, usePlaceState } from '../places/Places.jsx'
import { useFlag } from '../../hooks/useFlag.js'
import { Data, Window, Title, Text, Hint, Button, IconButton, Cluster, Field, Note, List, Menu, MenuItem, MenuFold, Table, TableRow, FormRow, Choice, Dialog, useKalmex, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { Problems, Refusal } from '../ui/pieces.jsx'
import { canManage } from '../../components/account/roles.js'
import { clearWorkspace } from '../../lib/workspace.js'

const RENAME_ICON = 'settings'    // the kit has no pencil icon

/** The small dialog that creates a business: its name, Create. */
function NewBusinessDialog({ onClose }) {
  const { t } = useTranslation()
  const { createBusiness } = useWorkspace()
  const [name, setName] = useState('')
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState(false)
  async function create(e) {
    e?.preventDefault()
    if (busy) return
    if (!name.trim()) { setProblems([refusal(t, 'ws.gate.nameMissing')]); return }
    setBusy(true); setProblems([])
    try { exit.allowReload(); await createBusiness(name) } catch (err) { exit.protect(); setProblems([refusalOf(t, err, 'ws.gate.failed')]); setBusy(false) }
  }
  const exit = useFormExit(!!name, busy, create, onClose)
  return (
    <Dialog id="new-business" title={t('ws.biz.new')} onClose={exit.close} data-testid="new-business-dialog">
      {exit.prompt}
      <form onSubmit={create} noValidate aria-label={t('ws.biz.new')}>
        <FormRow label={t('ws.biz.name')}>
          <Field label={t('ws.biz.newName')} name="new-business" autoComplete="organization" value={name} disabled={busy} aria-invalid={!!problems.length} onChange={(e) => setName(e.target.value)} />
        </FormRow>
        <Problems items={problems} />
        <WindowFoot plain away={<QuietButton onClick={exit.close}>{t('ws.biz.cancel')}</QuietButton>}>
          <Button variant="main" type="submit" vanish={false} disabled={busy} aria-busy={busy ? 'true' : undefined}>{busy ? t('ws.gate.creating') : t('ws.biz.create')}</Button>
        </WindowFoot>
      </form>
    </Dialog>
  )
}

/** The delete confirmation as its own dialog: what goes, the name typed, Delete. */
function DeleteBusinessDialog({ business, onClose }) {
  const { t } = useTranslation()
  const { toast } = useKalmex()
  const { workspace, client } = useWorkspace()
  const [typed, setTyped] = useState('')
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState(false)
  const [refused, setRefused] = useState(null)       // the server's "last business" refusal, as the centered pop-up
  const matches = typed.trim() === String(business.name || '').trim()
  async function remove(e) {
    e.preventDefault()
    if (!matches) { setProblems([refusal(t, 'ws.settings.deleteMismatch')]); return }
    setBusy(true); setProblems([])
    try {
      await client.deleteBusiness(business.id, typed)
      if (workspace && workspace.id === business.id) clearWorkspace()
      toast(t('ws.settings.deleted'))
      window.location.reload()
    } catch (err) {
      setBusy(false)
      if (err.code === 'last_business') setRefused(refusal(t, 'ws.biz.lastBusiness'))
      else setProblems([refusalOf(t, err, 'refusal.fallback.deleteBusiness')])
    }
  }
  if (refused) return <ErrorDialog refused={refused} onClose={onClose} />
  return (
    <Dialog id="delete-business" title={t('ws.settings.deleteNow', { name: business.name })} onClose={onClose} data-testid="delete-business-dialog">
      <form noValidate aria-label={t('ws.settings.delete')} onSubmit={remove}>
        <Problems items={problems} />
        <Text>{t('ws.settings.deleteWhat', { name: business.name })}</Text>
        <List no>
          {['business', 'chats', 'settings', 'connections', 'files'].map((k) => <li key={k}>{t(`ws.settings.deleteItem.${k}`)}</li>)}
        </List>
        <Note>{t('ws.settings.deleteNot')}</Note>
        <Note>{t('ws.settings.deleteRestore')}</Note>
        <FormRow label={t('ws.settings.deleteType')} note={<Data of="business">{business.name}</Data>}>
          <Field label={t('ws.settings.deleteType')} name="delete-name" autoComplete="off" value={typed} onChange={(e) => setTyped(e.target.value)} />
        </FormRow>
        <WindowFoot plain away={<QuietButton onClick={onClose}>{t('ws.biz.cancel')}</QuietButton>}>
          <Button variant="main" type="submit" vanish={false} disabled={!matches || busy} aria-busy={busy ? 'true' : undefined}>
            {busy ? t('ws.settings.deleting') : t('ws.settings.deleteNow', { name: business.name })}</Button>
        </WindowFoot>
      </form>
    </Dialog>
  )
}

/** A refusal said clearly: a pop-up in the middle of the screen with a round error mark, the words the person's own. */
function ErrorDialog({ refused, onClose }) {
  const { t } = useTranslation()
  const mark = (
    <svg className="k-label--bad" viewBox="0 0 48 48" width="48" height="48" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" aria-hidden="true" focusable="false">
      <circle cx="24" cy="24" r="21" /><path d="M24 13v14M24 34.5v.5" />
    </svg>
  )
  return (
    <Dialog id="error" title={t('app.error.label')} onClose={onClose} data-testid="error-dialog">
      <Refusal value={refused} look="text" box="stack" before={mark}>
        <Cluster><Button variant="main" vanish={false} onClick={onClose}>{t('ws.empty.dismiss')}</Button></Cluster>
      </Refusal>
    </Dialog>
  )
}

/** The only business of its owner is renamed, not deleted, from the switcher's list (the Settings save's own call). */
function RenameBusinessDialog({ business, onClose }) {
  const { t } = useTranslation()
  const { client } = useWorkspace()
  const [name, setName] = useState(business.name || '')
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState(false)
  async function save(e) {
    e?.preventDefault()
    if (busy) return
    if (!name.trim()) { setProblems([refusal(t, 'ws.gate.nameMissing')]); return }
    setBusy(true); setProblems([])
    try { await client.rename(name); exit.allowReload(); window.location.reload() }
    catch (err) { exit.protect(); setProblems([refusalOf(t, err, 'refusal.fallback.renameBusiness')]); setBusy(false) }
  }
  const exit = useFormExit(name !== business.name, busy, save, onClose)
  return (
    <Dialog id="rename-business" title={t('ws.biz.rename')} onClose={exit.close} data-testid="rename-business-dialog">
      {exit.prompt}
      <form onSubmit={save} noValidate aria-label={t('ws.biz.rename')}>
        <FormRow label={t('ws.biz.name')}>
          <Field label={t('ws.biz.name')} name="rename-business" autoComplete="organization" value={name} disabled={busy} aria-invalid={!!problems.length} onChange={(e) => setName(e.target.value)} />
        </FormRow>
        <Problems items={problems} />
        <WindowFoot plain away={<QuietButton onClick={exit.close}>{t('ws.biz.cancel')}</QuietButton>}>
          <Button variant="main" type="submit" vanish={false} disabled={busy} aria-busy={busy ? 'true' : undefined}>{t('ws.biz.renameSave')}</Button>
        </WindowFoot>
      </form>
    </Dialog>
  )
}

export function BusinessesWindow({ connectionsOn, onSignOut }) {
  const { t } = useTranslation()
  const { open: openPlace, onBack, onClose } = usePlaces()
  const recovery = useFlag('soft_delete').on
  const { auth } = useAuth()
  const { workspace, workspaces, openBusiness, client, formats } = useWorkspace()
  const [dialog, setDialog] = useState(null)       // null | 'new' | { delete: business } | { rename: business }
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState('')
  const [opened, setOpened] = usePlaceState('open', {})     // which categories are open
  const [deleted, setDeleted] = useState([])      // the businesses this person owns that wait for restore
  useEffect(() => {
    let alive = true
    client.deleted().then((list) => { if (alive) setDeleted(list) }).catch(() => {})
    return () => { alive = false }
  }, [client])
  if (!workspace) return null
  const all = (workspaces || []).some((w) => w.id === workspace.id) ? workspaces : [workspace, ...(workspaces || [])]
  const open = (id) => {
    const w = all.find((x) => x.id === id)
    if (!w || w.id === workspace.id) return
    setProblems([]); openBusiness({ id: w.id, name: w.name, role: w.role }).catch((e) => setProblems([refusalOf(t, e, 'refusal.fallback.openBusiness')]))
  }
  const options = all.map((w) => ({
    value: w.id, label: w.name, data: 'business', note: t(`ws.role.${w.role || 'member'}`), icon: 'business',
    // the only business is never offered for deletion: renaming it is (owners and admins, as in Settings)
    extra: all.length < 2
      ? (canManage(w.role) ? { icon: RENAME_ICON, label: t('ws.biz.renameOf', { name: w.name }), onClick: () => setDialog({ rename: w }) } : null)
      : w.role === 'owner' ? { icon: 'trash', label: t('ws.settings.deleteNow', { name: w.name }), onClick: () => setDialog({ delete: w }) } : null
  }))
  async function restore(w) {
    setBusy(`restore:${w.id}`); setProblems([])
    try { const back = await client.restore(w.id); await openBusiness({ id: w.id, name: (back && back.name) || w.name, role: 'owner' }) }
    catch (err) { setProblems([refusalOf(t, err, 'refusal.fallback.restoreBusiness')]); setBusy('') }
  }
  const signOut = onSignOut || (() => auth.signOut())
  const go = (name) => () => openPlace(name)
  // what a person looks for by its own name stands in the first level; what is looked up now and then is in two categories
  const places = [
    { testid: 'open-business-profile', icon: 'business', label: t('businessProfile.title'), go: go('settings:business-profile') },
    connectionsOn && { testid: 'open-connections', icon: 'link', label: t('ws.biz.connections'), go: go('connections') },
    { testid: 'open-models', icon: 'models', label: t('ws.biz.models'), go: go('models') },
    { testid: 'open-tasks', icon: 'tasks', label: t('ws.tasks.title'), go: go('/tasks') },
    { testid: 'open-facts', icon: 'brain', label: t('ws.biz.facts'), go: go('facts') },
    { testid: 'open-agent', icon: 'check', label: t('ws.biz.agent'), go: go('agent') },
  ].filter(Boolean)
  const groups = [
    { id: 'activity', icon: 'clock', title: t('ws.biz.group.activity'), rows: [
      { testid: 'open-actions', icon: 'clock', label: t('ws.biz.actions'), go: go('actions') },
      { testid: 'open-history', icon: 'history', label: t('ws.biz.history'), go: go('/history') },
      { testid: 'open-background', icon: 'tasks', label: t('ws.biz.background'), go: go('background') },
      { testid: 'open-usage', icon: 'usage', label: t('ws.biz.usage'), go: go('usage') }] },
    { id: 'settings', icon: 'settings', title: t('ws.biz.group.settings'), rows: [
      { testid: 'open-settings', icon: 'settings', label: t('ws.biz.settings'), go: go('settings') },
      { testid: 'open-security', icon: 'lock', label: t('sec.open'), go: go('security') },
      { testid: 'open-system-check', icon: 'check', label: t('check.title'), go: go('system-check') },
      recovery && { testid: 'open-recovery', icon: 'undo', label: t('ws.recovery.tab.recovery'), go: go('/recovery') }].filter(Boolean) },
  ]
  return (
    <div data-testid="businesses-window">
      <Window id="businesses" title={t('ws.biz.title')} onBack={onBack} onClose={onClose}>
        <div role="region" aria-label={t('ws.biz.current')} data-testid="business-current">
          <Title as="h3"><Data of="business">{workspace.name}</Data></Title>
          <Hint>{t(`ws.role.${workspace.role || 'member'}`)}</Hint>
        </div>
        <FormRow label={t('ws.biz.switch')} data-testid="business-switch-row" action={<IconButton icon="plus" label={t('ws.biz.new')} data-testid="new-business" vanish={false} onClick={() => setDialog('new')} />}>
          <Choice label={t('ws.biz.switch')} value={workspace.id} options={options} onChange={open} data-testid="business-choice" data-wrap-value=""
            searchLabel={t('ws.biz.search')} noMatch={t('ws.biz.noMatch')} more={(n) => t('ws.settings.more', { count: n })} />
        </FormRow>
        <Problems items={problems} />
        <Menu label={t('ws.biz.places')} data-testid="business-places">
          {places.map((r) => <MenuItem key={r.testid} icon={r.icon} onClick={r.go} data-testid={r.testid}>{r.label}</MenuItem>)}
          {groups.map((g) => (
            <MenuFold key={g.id} id={`places-${g.id}`} icon={g.icon} title={g.title} open={!!opened[g.id]} onToggle={(on) => setOpened((v) => ({ ...v, [g.id]: on }))} data-places={g.id}>
              <Menu label={g.title}>
                {g.rows.map((r) => <MenuItem key={r.testid} icon={r.icon} onClick={r.go} data-testid={r.testid}>{r.label}</MenuItem>)}
              </Menu>
            </MenuFold>
          ))}
          <MenuItem icon="logout" onClick={signOut}>{t('ws.signOut')}</MenuItem>
        </Menu>
        {deleted.length ? (
          <Menu label={t('ws.biz.deleted')}>
            <MenuFold id="deleted-businesses" icon="trash" title={t('ws.biz.deleted')} open={!!opened.deleted} onToggle={(on) => setOpened((v) => ({ ...v, deleted: on }))} note={<Data of="business">{String(deleted.length)}</Data>}>
              <Note>{t('ws.biz.deletedHint')}</Note>
              <Table cols="minmax(0, 1.4fr) minmax(0, 1fr) auto" label={t('ws.biz.deleted')}>
                {deleted.map((w) => (
                  <TableRow key={w.id} data-deleted-business={w.id}>
                    <Data title={w.name} of="business">{w.name}</Data>
                    <Hint>{t('ws.biz.erasedOn', { date: formats.date(w.erase_at) })}</Hint>
                    <Button variant="ghost" disabled={!!busy} onClick={() => restore(w)} aria-label={t('ws.biz.restoreOf', { name: w.name })}>
                      {busy === `restore:${w.id}` ? t('ws.biz.restoring') : t('ws.biz.restore')}</Button>
                  </TableRow>
                ))}
              </Table>
            </MenuFold>
          </Menu>
        ) : null}
      </Window>
      {dialog === 'new' ? <NewBusinessDialog onClose={() => setDialog(null)} /> : null}
      {dialog && dialog.delete ? <DeleteBusinessDialog business={dialog.delete} onClose={() => setDialog(null)} /> : null}
      {dialog && dialog.rename ? <RenameBusinessDialog business={dialog.rename} onClose={() => setDialog(null)} /> : null}
    </div>
  )
}
