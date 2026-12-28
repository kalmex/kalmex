import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Actions, Button, Choice, Cluster, Data, Dialog, Field, Icon, IconButton, Note, Stack, Table, TableRow, Window, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { useWorkspace } from '../WorkspaceProvider.jsx'
import { Problems } from '../../ui/pieces.jsx'
import { IssueRow, PhoneField, readablePhone, useFieldIssue } from '../FormFields.jsx'
import { refusalOf } from '../../backend/refusal.js'
import { useFormExit } from './useFormExit.jsx'
import { useKeptDraft, usePlaces } from '../../places/Places.jsx'
import { useLive } from '../../../live/useLive.js'
import './customers.css'

const PATH = '/customers'
const PLACE = 'settings:business-profile:customers'
const one = (id) => `/customers/${encodeURIComponent(id)}`
const FIELDS = ['name', 'company', 'kind', 'phone', 'email', 'address', 'notes']
const BLANK = { name: '', company: '', kind: '', phone: '', email: '', address: '', notes: '' }
const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
const draftOf = (row) => Object.fromEntries(FIELDS.map((key) => [key, row?.[key] ?? '']))

function Kind({ kinds = [], value, onChange, filter = false, ...props }) {
  const { t } = useTranslation()
  const options = [{ value: '', label: t(filter ? 'customers.allKinds' : 'businessProfile.none') },
    ...kinds.map(k => ({ value: k, label: t(`businessProfile.option.${k}`) }))]
  return <Choice {...props} label={t('customers.field.kind')} value={value} options={options} onChange={onChange} />
}

function RemoveCustomer({ row, onRemoved, onError, disabled, onBusy }) {
  const { t } = useTranslation()
  const { backend } = useWorkspace()
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  async function remove() {
    if (busy) return
    setBusy(true)
    onBusy?.(true)
    try {
      await backend.json(one(row.id), send('DELETE'))
      onRemoved()
    } catch (error) {
      onError(error)
    } finally {
      setAsking(false)
      setBusy(false)
      onBusy?.(false)
    }
  }
  return <span data-remove-customer="">
    <IconButton icon="trash" vanish={false} label={t('customers.delete.open')} disabled={disabled || busy}
      onClick={() => setAsking(true)} data-testid="customer-delete" />
    {asking && <Dialog id="customer-delete" title={t('customers.delete.title', { name: row.name })} onClose={() => setAsking(false)}>
      <Stack>
        <Note>{t('customers.delete.body')}</Note>
        <WindowFoot plain away={<QuietButton data-focus-first="" disabled={busy} onClick={() => setAsking(false)}>{t('customers.delete.keep')}</QuietButton>}>
          <Button variant="main" disabled={busy} onClick={remove}>{t('customers.delete.confirm')}</Button>
        </WindowFoot>
      </Stack>
    </Dialog>}
  </span>
}

/** The list, or one customer: `id` of the open place ('new': a new one). The list stays here while one is open, so Back
 *  finds its search, its rows and its scroll; what changed meanwhile is read behind it. */
export function CustomersWindow({ id, settingsView }) {
  const { t } = useTranslation()
  const { backend } = useWorkspace()
  const { open, back, onBack, onClose } = usePlaces()
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState('')
  const [recent, setRecent] = useState(false)
  const [asked, setAsked] = useState('')
  const [page, setPage] = useState(null)
  const [reload, setReload] = useState(0)
  const [problem, setProblem] = useState(null)
  const [more, setMore] = useState(false)

  useEffect(() => {
    const timer = setTimeout(() => setAsked(query.trim()), 250)
    return () => clearTimeout(timer)
  }, [query])

  const url = PATH + '?' + new URLSearchParams({ q: asked, kind, recent })
  const read = useRef({ url: '', shown: 0 })
  read.current = { url: read.current.url, shown: page?.customers.length || 0 }
  useEffect(() => {
    let active = true
    // the same question again: as many rows as are shown, so the place in a long list is not lost
    const wanted = read.current.url === url ? read.current.shown : 0
    async function load() {
      let next = await backend.json(url)
      while (active && next.more && next.customers.length < wanted) {
        const more = await backend.json(`${url}&offset=${next.customers.length}`)
        if (!more.customers.length) break
        next = { ...more, customers: [...next.customers, ...more.customers] }
      }
      return next
    }
    load().then((next) => { if (active) { read.current.url = url; setPage(next); setProblem(null) } })
      .catch((e) => { if (active) setProblem(refusalOf(t, e, 'customers.error.load')) })
    return () => { active = false }
  }, [backend, url, reload])
  const again = () => setReload((n) => n + 1)
  const listed = !id
  useEffect(() => { if (listed && read.current.url) again() }, [listed])
  useLive(['actions.done'], () => { if (listed) again() })          // a customer added or changed in the chat stands here at once

  async function showMore() {
    if (more || !page) return
    setMore(true)
    try {
      const next = await backend.json(`${url}&offset=${page.customers.length}`)
      setPage((current) => current === page ? { ...next, customers: [...current.customers, ...next.customers] } : current)
    } catch (e) {
      setProblem(refusalOf(t, e, 'customers.error.load'))
    } finally {
      setMore(false)
    }
  }

  function saved() {
    setQuery('')
    setAsked('')
    setKind('')
    setRecent(true)
    setPage(null)
    back({})
  }
  if (id) {
    return <OneCustomer key={id} id={id === 'new' ? null : id} settingsView={settingsView} kinds={page?.kinds || []} onSaved={saved} canChange={!!page?.can_change} onBack={onBack} onClose={onClose}
      onOpen={(other) => open(`${PLACE}:${other}`)} />
  }

  const rows = page?.customers || []
  const searching = asked.length > 0 || !!kind
  const canChange = !!page?.can_change
  const title = t('customers.title')
  return (
    <Window id="customers" title={title} onBack={onBack} onClose={onClose} data-testid="customers">
      <div data-customers-list>
        <Stack>
          <div data-customers-bar>
            <Field label={t('customers.searchLabel')} placeholder={t('customers.search')} value={query} type="search"
              autoComplete="off" maxLength={200} onChange={(e) => setQuery(e.target.value)} data-testid="customers-search" />
            {page && <Kind kinds={page.kinds} value={kind} onChange={setKind} filter />}
            {canChange ? <Button variant="main" icon="plus" onClick={() => open(`${PLACE}:new`)}>{t('customers.add')}</Button> : null}
          </div>
          {!page && !problem ? <Note>{t('ws.settings.loading')}</Note> : null}
          <Problems items={[problem]} />
          {page && !rows.length ? (
            <div data-customers-empty>
              <p className="k-lead"><strong>{t(searching ? 'customers.noMatch' : 'customers.empty')}</strong></p>
              {searching ? null : <Note>{t(canChange ? 'customers.emptyHint' : 'customers.emptyMember')}</Note>}
            </div>
          ) : null}
          {rows.length ? (
            <Table label={title} stack={false} end cols="minmax(0, 1.2fr) minmax(0, 1fr) minmax(0, 1.4fr) auto" data-customers-table=""
              head={[t('customers.col.name'), t('customers.col.phone'), t('customers.col.email'), '']}>
              {rows.map((row) => (
                <TableRow key={row.id} onClick={() => open(`${PLACE}:${row.id}`)} data-customer={row.id}>
                  <span data-customer-name><Data of="business">{row.name}</Data>
                    {row.company ? <small><Data of="business">{row.company}</Data></small> : null}</span>
                  <Data of="business">{readablePhone(row.phone, settingsView)}</Data>
                  <Data of="business">{row.email}</Data>
                  {canChange ? <RemoveCustomer row={row} onRemoved={again}
                    onError={e => setProblem(refusalOf(t, e, 'customers.error.delete'))} /> : <Icon name="forward" />}
                </TableRow>
              ))}
            </Table>
          ) : null}
          {rows.length ? <Note>{t('customers.count', { count: page.total })}</Note> : null}
          {page?.more ? <Cluster><Button variant="ghost" disabled={more} onClick={showMore}>{t('customers.more')}</Button></Cluster> : null}
        </Stack>
      </div>
    </Window>
  )
}

function OneCustomer({ id, kinds, settingsView, onSaved, canChange, onBack, onClose, onOpen }) {
  const { t } = useTranslation()
  const { backend } = useWorkspace()
  const fresh = id === null
  const [row, setRow] = useState(fresh ? { ...BLANK, id: null, updated_at: null } : null)
  const typed = useKeptDraft()
  const [draft, setDraft] = useState(fresh ? typed.before?.draft || { ...BLANK } : null)
  const [writable, setEditable] = useState(false)
  const editable = fresh ? canChange : writable
  const [problem, setProblem] = useState(null)
  const issue = useFieldIssue(t, FIELDS, 'customers.field.')
  const [same, setSame] = useState(null)
  const [busy, setBusy] = useState(false)
  const [gone, setGone] = useState(false)
  const saving = useRef(false)
  const [turn, setTurn] = useState(0)

  useEffect(() => {
    if (fresh) return undefined
    let active = true
    backend.json(one(id))
      .then((next) => { if (!active) return
        const before = next.can_change && typed.before
        setRow(before ? before.row : next.customer); setDraft(before ? before.draft : draftOf(next.customer)); setEditable(next.can_change) })
      .catch((e) => { if (active) { setGone(e?.code === 'customer_missing' || e?.status === 404); setProblem(refusalOf(t, e, 'customers.error.load')) } })
    return () => { active = false }
  }, [backend, id, fresh, turn]) // eslint-disable-line react-hooks/exhaustive-deps

  const dirty = !!row && !!draft && editable && FIELDS.some((key) => (draft[key] ?? '') !== (row[key] ?? ''))
  useLive(['actions.done'], () => { if (!dirty && !saving.current) setTurn(n => n + 1) })          // never over words being typed

  async function save(event, force = false) {
    event?.preventDefault?.()
    if (!dirty || saving.current) return false
    if (!draft.name.trim()) { issue.show({ field: 'name', reason: 'required' }); return false }
    saving.current = true
    setBusy(true)
    setProblem(null)
    issue.clear()
    try {
      if (fresh) {
        const made = await backend.json(PATH, send('POST', { ...draft, force }))
        if (!made.added) { setSame(made.existing); return false }
        setSame(null)
        onSaved()
        return true
      }
      await backend.json(one(id), send('PUT', { ...draft, version: row.updated_at }))
      onSaved()
      return true
    } catch (e) {
      setGone(e?.code === 'customer_missing')
      if (!issue.show(e)) setProblem(refusalOf(t, e, 'customers.error.save'))
      return false
    } finally {
      saving.current = false
      setBusy(false)
    }
  }

  const exit = useFormExit(dirty, busy, save, onClose, onBack, { draft: typed, words: row && draft && editable ? { row, draft } : null })
  const set = (key) => (value) => { setDraft((d) => ({ ...d, [key]: value })); setProblem(null); issue.clear(); setSame(null) }
  const text = (key, extra = {}) => (
    <IssueRow customer issue={issue} label={t(`customers.field.${key}`)} field={key}>
      <Field label={t(`customers.field.${key}`)} value={draft?.[key] ?? ''} onChange={e => set(key)(e.target.value)} readOnly={!editable}
        maxLength={key === 'notes' ? 4000 : key === 'email' ? 254 : key === 'address' ? 400 : 200}
        aria-invalid={issue.invalid(key)} aria-describedby={issue.invalid(key) ? 'issue-' + key : undefined} {...extra} />
    </IssueRow>
  )

  const content = (
    <>
      {exit.prompt}
      {!draft && !problem ? <Note>{t('ws.settings.loading')}</Note> : null}
      {!draft ? <Problems items={[problem]} /> : null}
      {!draft && gone ? <Button variant="ghost" onClick={onBack}>{t('customers.backToList')}</Button> : null}
      {draft ? (
        <form onSubmit={save} noValidate aria-label={t('customers.title')}>
          <Stack data-customer-fields inert={busy ? '' : undefined}>
            {!editable ? <Note>{t('ws.settings.readOnly')}</Note> : null}
            {text('name')}
            {text('company')}
            <IssueRow customer issue={issue} label={t('customers.field.kind')} field="kind">
              <Kind kinds={kinds} value={draft.kind} onChange={set('kind')} disabled={!editable} aria-invalid={issue.invalid('kind')} aria-describedby={issue.invalid('kind') ? 'issue-kind' : undefined} />
            </IssueRow>
            <IssueRow customer issue={issue} label={t('customers.field.phone')} field="phone">
              <PhoneField view={settingsView} label={t('customers.field.phone')} value={draft.phone} maxLength={60}
                disabled={!editable} onChange={set('phone')} aria-invalid={issue.invalid('phone')} aria-describedby={issue.invalid('phone') ? 'issue-phone' : undefined} />
            </IssueRow>
            {text('email', { type: 'email', inputMode: 'email', autoComplete: 'off' })}
            {text('address', { placeholder: t('customers.addressHint') })}
            {text('notes', { multiline: true, rows: 3 })}
          </Stack>
          {same ? (
            <Stack data-customer-same>
              <Note><Data of="business">{same.name}</Data> {t(same.same === 'email' ? 'customers.same.email' : 'customers.same.phone')}</Note>
              <WindowFoot plain away={<QuietButton disabled={busy} onClick={() => save(null, true)}>{t('customers.same.anyway')}</QuietButton>}>
                <Button variant="main" onClick={() => onOpen(same.id)}>{t('customers.same.open')}</Button>
              </WindowFoot>
            </Stack>
          ) : null}
          <Problems items={[problem]} />
          {editable ? (
            <Actions>
              {!fresh && <RemoveCustomer row={row} disabled={busy} onBusy={setBusy} onRemoved={onBack}
                onError={e => { setGone(e?.code === 'customer_missing'); setProblem(refusalOf(t, e, 'customers.error.delete')) }} />}
              <QuietButton disabled={busy} onClick={exit.back || exit.close}>{t('customers.cancel')}</QuietButton>
              <Button type="submit" variant="main" vanish={false} disabled={busy || !dirty}>{t('customers.save')}</Button>
            </Actions>
          ) : null}
        </form>
      ) : null}
    </>
  )
  const common = { id: 'customers', onBack: exit.back, onClose: exit.close, 'data-testid': 'customer' }
  return !fresh && row
    ? <Window {...common} title={row.name} titleData="business">{content}</Window>
    : <Window {...common} title={fresh ? t('customers.new') : t('customers.title')}>{content}</Window>
}
