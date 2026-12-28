import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DoneLight, WordList, NumberField, Data, Actions, Button, Choice, Cluster, Field, FormRow, IconButton, KeyValue, Menu, MenuFold, MenuItem, Note, SectionHead, Stack, Window, WindowFoot, QuietButton, Segments, Segment } from '@kalmex/ui/react'
import { useWorkspace } from '../WorkspaceProvider.jsx'
import { currencyRows } from '../currencyRows.js'
import { Problems } from '../../ui/pieces.jsx'
import { useFormExit } from './useFormExit.jsx'
import { useKeptDraft, usePlaceState, usePlaces } from '../../places/Places.jsx'
import { refusal, refusalOf } from '../../backend/refusal.js'
import './business-profile.css'

const PATH = '/business/profile'

const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

function hasValue(value) {
  if (typeof value === 'string') return value.trim().length > 0
  if (Array.isArray(value)) return value.length > 0
  if (value && typeof value === 'object') return Object.values(value).some(hasValue)
  return value !== null && value !== undefined && value !== ''
}

const original = Symbol('original position')

function visible(path, key, item) {
  if (path !== 'services') return true
  if (key === 'currency') return false      // chosen beside the price, never a row of its own
  if (key === 'duration_minutes') return item?.price_unit === 'per session'
  if (key === 'job_time' || key === 'job_unit') return item?.price_unit === 'per job'
  return true
}

/** The currency of one service, beside its price. The business's own currency is stored as none, so it follows the business. */
function CurrencyChoice({ value, codes, onChange }) {
  const { t, i18n } = useTranslation()
  const { formats } = useWorkspace()
  const rows = useMemo(() => currencyRows(codes.map((code) => ({ code })), i18n.language, t, true), [codes, i18n.language, t])
  return <Choice label={t('ws.settings.currency')} value={value || formats.currency} options={rows} data-short="" data-choice="service-currency"
    onChange={(code) => onChange(code === formats.currency ? null : code)} searchAfter={0}
    searchLabel={t('ws.settings.currencySearch')} noMatch={t('ws.settings.noMatch')} />
}

function ProfileFields({ schema, path, value, onChange, editable, issues = [], currency, currencies, onCurrency }) {
  const { t } = useTranslation()
  const { formats } = useWorkspace()
  const label = t(`businessProfile.field.${path}`)
  const optionLabel = (option) => t(`businessProfile.option.${option}`, { defaultValue: option })
  const optionsOf = (values, format = optionLabel) => values.map((item) => ({ value: String(item), label: format(item) }))
  const choice = (title, selected, options, choose) => (
    <Choice label={title} value={selected === null || selected === undefined ? '' : String(selected)} options={options}
      empty={t('businessProfile.none')} searchLabel={t('businessProfile.search')} noMatch={t('ws.settings.noMatch')}
      more={(count) => t('ws.settings.more', { count })} onChange={choose} />
  )
  const issue = issues.find(i => i.group + '.' + i.field === path)
  const row = (control, action) => <FormRow label={label} data-profile-field={path} action={action} data-invalid={issue ? '' : undefined}
    note={issue && <Problems items={[issue.problem]} />}>{control}</FormRow>
  const blank = { value: '', label: t('businessProfile.none') }

  if (schema.type === 'object') {
    return <Stack>{Object.entries(schema.fields).filter(([key]) => visible(path, key, value)).map(([key, spec]) => (
      <ProfileFields key={key} schema={spec} path={`${path}.${key}`} value={value?.[key]} editable={editable}
        issues={key === 'price_unit' ? issues.map(i => visible(path, i.field, value) ? i : { ...i, field: key }) : issues}
        currency={value?.currency} currencies={schema.fields.currency?.options} onCurrency={(code) => onChange({ ...value, currency: code })}
        onChange={(next) => onChange({ ...value, ...(key === 'job_time' && next != null && !value.job_unit ? { job_unit: 'hours' } : {}), [key]: next })} />
    ))}</Stack>
  }

  if (schema.type === 'array') {
    const items = value || []
    const update = (index, next) => onChange(items.map((item, i) => i === index ? next : item))
    const remove = (index) => onChange(items.filter((_, i) => i !== index))
    if (schema.item.type === 'string') return row(
      <WordList label={label} value={items} onChange={editable ? onChange : null} max={schema.max}
        invalid={!!issue} hint={t('businessProfile.wordHint')} none={t('businessProfile.listNone')}
        full={t('businessProfile.wordLimit', { count: schema.max })}
        removeLabel={item => t('businessProfile.removeItem', { item })} />)
    if (!editable && !items.length) return row(<Note>{t('businessProfile.listNone')}</Note>)
    if (!editable && schema.item.type === 'choice') return row(<Note>{items.map(optionLabel).join(', ')}</Note>)
    // several of a fixed list: every choice stands there and a press turns it on or off
    if (schema.item.type === 'choice') return row(
      <Segments label={label}>{schema.item.options.map((option) => (
        <Segment key={option} on={items.includes(option)} disabled={!items.includes(option) && items.length >= schema.max}
          onClick={() => onChange(schema.item.options.filter((o) => (o === option) !== items.includes(o)))}>{optionLabel(option)}</Segment>
      ))}</Segments>)
    const add = editable && items.length < schema.max && (
      <Button variant="ghost" icon="plus" onClick={() => onChange([...items, {}])}>{t(`businessProfile.add.${path}`)}</Button>)
    if (!items.length) return <SectionHead title={label} action={add} />
    return (
      <Stack>
        {items.map((item, index) => {
          const title = item.name || t('businessProfile.entry', { count: index + 1 })
          const removeItem = editable ? <IconButton icon="trash" vanish={false} label={t('businessProfile.removeItem', { item: title })} onClick={() => remove(index)} /> : null
          return (
            <Stack key={index} data-entry="">
              <SectionHead title={item.name ? <Data of="business">{item.name}</Data> : title} action={removeItem} />
              <ProfileFields schema={schema.item} path={path} value={item} editable={editable}
                issues={issues.filter(i => i.index === index)} onChange={(next) => update(index, next)} />
            </Stack>
          )
        })}
        {add && <Cluster>{add}</Cluster>}
      </Stack>
    )
  }

  if (!editable) {
    if (!hasValue(value)) return null
    let shown = value
    if (schema.type === 'number') shown = path === 'services.price' ? formats.rate(value, currency || undefined) : formats.number(value)
    if (schema.type === 'integer') shown = t('businessProfile.minutes', { count: value })
    if (schema.type === 'choice') shown = optionLabel(value)
    return <KeyValue label={label}><Data of="business">{shown}</Data></KeyValue>
  }

  if (path === 'services.starting_price') return row(
    <Button aria-label={label} pressed={value === 'yes'} onClick={() => onChange(value === 'yes' ? null : 'yes')}>
      {optionLabel(value === 'yes' ? 'yes' : 'no')}
    </Button>)
  if (schema.type === 'choice') {
    const options = optionsOf(schema.options.filter(option => path !== 'services.price_unit' || option !== 'from'))
    // a time with no unit yet reads as hours (the unit is stored with the time)
    const unit = path === 'services.job_unit'
    return row(choice(label, unit ? value || 'hours' : value, unit ? options : [blank, ...options], next => onChange(next || null)))
  }
  if (schema.type === 'integer' || schema.type === 'number') {
    return row(<NumberField label={label} min={schema.min} max={schema.max} step={schema.step}
      value={value} aria-invalid={!!issue} onChange={next => onChange(next === '' ? null : next)} />,
      path === 'services.price' && currencies && <CurrencyChoice value={currency} codes={currencies} onChange={onCurrency} />)
  }
  return row(<Field label={label} value={value ?? ''} aria-invalid={!!issue} minLength={schema.min} maxLength={path === 'services.name' ? undefined : schema.max}
    onChange={(e) => onChange(e.target.value)} />)
}

function ProfileSuggestion({ suggestion, schema, editable, disabled, onDecide }) {
  const { t } = useTranslation()
  const [group, field] = suggestion.field.split('.')
  const spec = field ? schema[group].fields[field] : schema[group]
  const label = t(field ? `businessProfile.field.${suggestion.field}` : `businessProfile.group.${group}`)
  return (
    <Stack>
      <SectionHead title={t('businessProfile.suggests', { field: label })} note={suggestion.source_note ? <Data of="business">{suggestion.source_note}</Data> : null} />
      {hasValue(suggestion.value)
        ? <ProfileFields schema={spec} path={suggestion.field} value={suggestion.value} editable={false} />
        : <Note>{t('businessProfile.suggestClear')}</Note>}
      {editable ? <WindowFoot plain away={<QuietButton disabled={disabled} onClick={() => onDecide(suggestion.id, false)}>{t('businessProfile.dismiss')}</QuietButton>}>
   <Button variant="main" disabled={disabled} onClick={() => onDecide(suggestion.id, true)}>{t('businessProfile.accept')}</Button>
 </WindowFoot> : null}
    </Stack>
  )
}

function changes(schema, saved, draft) {
  const patch = {}
  for (const [group, spec] of Object.entries(schema)) {
    if (JSON.stringify(saved[group]) === JSON.stringify(draft[group])) continue
    if (spec.type === 'array') patch[group] = draft[group]
    else {
      patch[group] = Object.fromEntries(Object.keys(draft[group]).filter(
        (field) => JSON.stringify(saved[group][field]) !== JSON.stringify(draft[group][field])
      ).map((field) => [field, draft[group][field]]))
    }
  }
  return patch
}

function positioned(profile) {
  return { ...profile, services: profile.services.map((item, index) => ({ ...item, [original]: index })) }
}

function issueMessage(t, issue, draft, schema) {
  const field = t(`businessProfile.field.${issue.group}.${issue.field}`)
  const spec = schema[issue.group]?.fields?.[issue.field]
  if (spec?.item?.type === 'string' && draft[issue.group][issue.field].some(word => [...word].length > spec.item.max)) {
    return refusal(t, 'businessProfile.wordLength', { limit: spec.item.max })
  }
  const value = draft[issue.group]?.filter?.(hasValue)[issue.index]?.[issue.field]
  const limit = schema[issue.group]?.item?.fields?.[issue.field]?.max
  const reason = typeof value === 'string' && [...value].length > limit ? 'length'
    : { price: 'price', duration_minutes: 'duration', job_time: 'time',
    name: 'required' }[issue.field] || 'invalid'
  const vars = { field: field.toLocaleLowerCase(), limit }
  // each reason names its own line inside the selection (the guard reads the named lines there)
  if (Number.isInteger(issue.index)) {
    return refusal(t, 'form.entry', { number: issue.index + 1, message: t(
      reason === 'length' ? 'form.length' : reason === 'price' ? 'form.price' : reason === 'duration' ? 'form.duration'
        : reason === 'time' ? 'form.time' : reason === 'required' ? 'form.required' : 'form.invalid', vars) })
  }
  return refusal(t, reason === 'length' ? 'form.length' : reason === 'price' ? 'form.price' : reason === 'duration' ? 'form.duration'
    : reason === 'time' ? 'form.time' : reason === 'required' ? 'form.required' : 'form.invalid', { field, limit })
}

/** `group`: the group it opens on, scrolled into view. */
export function BusinessProfileWindow({ onBack, onClose, group: asked }) {
  const { t } = useTranslation()
  const { open } = usePlaces()
  const typed = useKeptDraft()
  const { backend } = useWorkspace()
  const [view, setView] = useState(null)
  const [draft, setDraft] = useState(null)
  const [suggestions, setSuggestions] = useState([])
  const [groupsOpen, setGroupsOpen] = usePlaceState('open', asked ? { [asked]: true } : {})
  const [found, setFound] = usePlaceState('found', false)      // the asked group was shown once: Back leaves the scroll alone
  const loaded = !!view
  useEffect(() => {
    if (!loaded || !asked || found) return
    setFound(true)
    const section = document.getElementById('k-fold-profile-' + asked)
    section?.parentElement?.scrollIntoView({ block: 'start' })
  }, [loaded, asked, found, setFound])
  const [issues, setIssues] = useState([])
  const [formRevision, setFormRevision] = useState(0)
  const saving = useRef(false)
  useEffect(() => {
    if (!issues.length) return
    const frame = requestAnimationFrame(() => {
      const target = document.querySelector('[data-profile-fields] [data-invalid]')
      const control = target?.querySelector('input') || target?.querySelector('button')
      control?.focus({ preventScroll: true })
      const entry = target?.closest('[data-entry]')
      const container = target?.closest('[data-profile-fields]')
      if (entry && target.offsetTop - entry.offsetTop < container.clientHeight / 2) entry.scrollIntoView({ block: 'start' })
      else target?.scrollIntoView({ block: 'center' })
    })
    return () => cancelAnimationFrame(frame)
  }, [issues])
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState(false)
  const [problem, setProblem] = useState(null)
  const [reload, setReload] = useState(0)
  useEffect(() => {
    let active = true
    Promise.all([backend.json(PATH), backend.json(`${PATH}/suggestions`)])
      .then(([next, list]) => {
        if (!active) return
        // words typed before the window was built again stand on the version they were typed over, so a save over
        // someone else's change is refused as always
        const before = next.can_change && typed.before
        setView(before ? { ...before.view, can_change: true } : next)
        setDraft(before ? before.draft : positioned(next.profile))
        setSuggestions(list.suggestions)
        setProblem(null)
      })
      .catch((e) => { if (active) setProblem(refusalOf(t, e, 'businessProfile.loadError')) })
    return () => { active = false }
  }, [backend, reload]) // eslint-disable-line react-hooks/exhaustive-deps

  const patch = view ? changes(view.schema, view.profile, draft) : {}
  const dirty = Object.keys(patch).length > 0

  async function store(action, refused) {
    if (saving.current) return false
    saving.current = true
    setProblem(null)
    setSaved(false)
    setBusy(true)
    try {
      const next = await action()
      const errors = (next.issues || []).map(i => ({ ...i, problem: issueMessage(t, i, draft, view.schema) }))
      const updated = positioned(next.profile)
      for (const group of new Set(errors.map(i => i.group))) {
        const rejected = errors.filter(i => i.group === group)
        if (!Array.isArray(draft[group])) {
          for (const { field } of rejected) updated[group] = { ...updated[group], [field]: draft[group][field] }
          continue
        }
        let slot = 0
        updated[group] = draft[group].filter(hasValue).map((row, index) => {
          const issue = rejected.find(i => i.index === index)
          if (!issue) return updated[group][slot++]
          return { ...row, [original]: issue.retained ? slot++ : null }
        })
      }
      setIssues(errors)
      if (errors.length) setGroupsOpen(current => ({ ...current, [errors[0].group]: true }))
      setView(next)
      setFormRevision(n => n + 1)
      setDraft(updated)
      if (next.decision) setSuggestions(current => current.filter(item => item.id !== next.decision.id))
      setSaved(!next.refused)
      return !errors.length
    } catch (e) {
      setProblem(refused(e))
      return false
    } finally {
      saving.current = false
      setBusy(false)
    }
  }

  function save(event) {
    event?.preventDefault()
    if (!dirty || busy) return false
    const origins = {}
    for (const [key, rows] of Object.entries(patch)) {
      if (!Array.isArray(rows)) continue
      origins[key] = rows.map(row => row[original] ?? null)
      patch[key] = rows.map(row => {
        const copy = { ...row }
        for (const [field, spec] of Object.entries(view.schema[key].item.fields)) {
          if (!['integer', 'number'].includes(spec.type) || typeof row[field] !== 'string') continue
          const raw = row[field].trim().replace(',', '.')
          if (/^(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)$/.test(raw) && Number.isFinite(Number(raw))) copy[field] = Number(raw)
        }
        return copy
      })
    }
    return store(async () => {
      const response = await backend.request(PATH, send('PUT', { ...patch, _version: view.profile.updated_at, _rows: origins }))
      const result = await response.json()
      if (response.status === 422 && result.issues) return { ...view, refused: true, issues: result.issues }
      if (!response.ok) throw result
      return result
    }, e => refusalOf(t, e, 'businessProfile.saveError', { codes: { profile_changed: 'form.conflict' } }))
  }

  const words = useMemo(() => view && { view, draft }, [view, draft])
  const exit = useFormExit(dirty, busy, save, onClose, onBack, { draft: typed, words })

  function decide(id, accept) {
    store(() => backend.json(`${PATH}/suggestions/${encodeURIComponent(id)}`, send('POST', { accept })), (e) => refusalOf(t, e, 'businessProfile.decisionError'))
  }

  const title = t('businessProfile.title')
  return (
    <Window id="business-profile" title={title} onBack={exit.back} onClose={exit.close} data-testid="business-profile">
      {exit.prompt}
      {!view && !problem ? <Note>{t('ws.settings.loading')}</Note> : null}
      {!view ? <Problems items={[problem]} /> : null}
      {!view && problem ? <Button variant="ghost" onClick={() => { setProblem(null); setReload((count) => count + 1) }}>
        {t('businessProfile.retry')}
      </Button> : null}
      {view ? <form onSubmit={save} noValidate aria-label={title}>
        <Stack data-profile-fields inert={busy ? '' : undefined}>
          {!view.can_change ? <Note>{t('ws.settings.readOnly')}</Note> : null}
          <Menu label={title}>
            <MenuItem icon="business" onClick={exit.leave(() => open('settings:profile'))} data-profile-group="basics">{t('businessProfile.basics')}</MenuItem>
            <MenuItem icon="person" onClick={exit.leave(() => open('settings:business-profile:customers'))} data-profile-group="customers">
              {t('businessProfile.group.customers')}
            </MenuItem>
            {Object.entries(view.schema).map(([group, spec]) => {
              const pending = suggestions.filter((item) => item.field.split('.')[0] === group)
              const showPrompt = spec.type === 'object' && !hasValue(draft[group]) &&
                (view.can_change || !Object.values(spec.fields).some(field => field.type === 'array'))
              return (
                <MenuFold key={group} id={`profile-${group}`} title={t(group === 'customers' ? 'businessProfile.audience' : `businessProfile.group.${group}`)}
                  open={!!groupsOpen[group]} onToggle={(open) => setGroupsOpen((current) => ({ ...current, [group]: open }))}
                  note={pending.length ? t('businessProfile.pending', { count: pending.length }) : undefined} data-profile-group={group === 'customers' ? 'audience' : group}>
                  {groupsOpen[group] ? <Stack>
                    {pending.map((item) => <ProfileSuggestion key={item.id} suggestion={item} schema={view.schema} editable={view.can_change}
                      disabled={busy || dirty} onDecide={decide} />)}
                    {pending.length && dirty ? <Note>{t('businessProfile.saveBeforeDeciding')}</Note> : null}
                    {showPrompt ? <Note>{t(view.can_change ? `businessProfile.empty.${group}` : 'businessProfile.emptyReadOnly')}</Note> : null}
                    <ProfileFields key={formRevision} schema={spec} path={group} value={draft[group]} editable={view.can_change} issues={issues.filter(i => i.group === group)}
                      onChange={next => {
                        if (busy) return
                        setIssues([])
                        setProblem(null)
                        setDraft(current => ({ ...current, [group]: next }))
                        setSaved(false)
                      }} />
                  </Stack> : null}
                </MenuFold>
              )
            })}
          </Menu>
        </Stack>
        {view.can_change ? <>
          <Problems items={[problem || issues.find(i => !groupsOpen[i.group] || Number.isInteger(i.index))?.problem]} />
          <Actions>
          <Button type="submit" variant="main" vanish={false} disabled={busy || !dirty}>{t('businessProfile.save')}</Button>
          {dirty ? <QuietButton disabled={busy} onClick={() => { setIssues([]); setFormRevision(n => n + 1); setDraft(positioned(view.profile)); setSaved(false); setProblem(null) }}>{t('ws.settings.discard')}</QuietButton> : null}
          {saved ? <DoneLight>{t(issues.length ? 'form.partial' : 'ws.settings.savedShort')}</DoneLight> : null}
        </Actions></> : null}
      </form> : null}
    </Window>
  )
}
