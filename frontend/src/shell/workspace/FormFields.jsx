import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Choice, Field, FormRow } from '@kalmex/ui/react'
import { countryName } from '../../lib/format.js'
import { refusal } from '../backend/refusal.js'
import { Refusal } from '../ui/pieces.jsx'

export function useFieldIssue(t, fields, prefix) {
  const [issue, setIssue] = useState(null)
  useEffect(() => {
    if (!issue) return
    const frame = requestAnimationFrame(() => {
      const row = document.querySelector('[data-field-error]')
      const target = issue.reason === 'country' ? row?.querySelector('button') : row?.querySelector('input,textarea,button[aria-invalid]')
      target?.focus({ preventScroll: true })
      row?.scrollIntoView({ block: 'center' })
    })
    return () => cancelAnimationFrame(frame)
  }, [issue])
  function show(error) {
    const { field, reason, limit } = error || {}
    if (!fields.includes(field) || !reason) return false
    const vars = { field: t(prefix + field).toLocaleLowerCase(), limit }
    const problem = reason === 'long' ? refusal(t, 'form.length', vars)
      : reason === 'required' ? refusal(t, 'form.required', vars)
      : reason === 'country' || (field === 'phone' && reason === 'form') ? refusal(t, 'form.phoneCountry')
      : reason === 'digits' ? refusal(t, 'form.phoneDigits')
      : field === 'email' ? refusal(t, 'form.emailFormat') : refusal(t, 'form.invalid', vars)
    setIssue({ field, reason, problem })
    return true
  }
  const invalid = field => issue?.field === field
  return { show, invalid, problem: issue?.problem, clear: () => setIssue(null) }
}

export function IssueRow({ issue, field, label, customer, children }) {
  const invalid = issue.invalid(field)
  return <FormRow label={label} data-customer-field={customer ? field : undefined}
    data-invalid={invalid ? '' : undefined} data-field-error={invalid ? field : undefined}
    note={invalid && <Refusal value={issue.problem} look="inline" />} noteId={'issue-' + field}>
    {children}
  </FormRow>
}

export function countryChoices(view, language) {
  const codes = view?.options?.countries || []
  const lang = /-(XA|XB)$/i.test(language) ? 'en' : language
  return codes.map(code => ({ value: code, label: countryName(code, lang, codes), words: code, data: 'business' }))
    .sort((a, b) => a.label.localeCompare(b.label, lang))
}

function splitPhone(value, view, preferred) {
  const codes = view?.options?.dialing_codes || {}
  const country = preferred || view?.settings?.country || ''
  const raw = value || ''
  if (!raw.startsWith('+')) return { country, local: raw }
  const match = [country, ...Object.keys(codes)].find(k => codes[k] && raw.startsWith(codes[k]))
  return match ? { country: match, local: raw.slice(codes[match].length).trimStart() } : { country: '', local: raw }
}

function grouped(local) {
  return local.replace(/^(\d{1,4})(\d{3})(\d{4})(?= |$)/, '$1 $2 $3')
}

export function readablePhone(value, view) {
  const { country, local } = splitPhone(value, view)
  const code = view?.options?.dialing_codes?.[country]
  return code && value?.startsWith('+') ? code + ' ' + grouped(local) : value
}

export function PhoneField({ view, value, onChange, label, disabled, maxLength, ...props }) {
  const { t, i18n } = useTranslation()
  const [typed, setTyped] = useState(null)
  const codes = view?.options?.dialing_codes || {}
  const options = useMemo(() => countryChoices(view, i18n.language).map(row => ({
    value: row.value, label: row.label + ' ' + codes[row.value], words: row.words, data: 'business'
  })), [view, i18n.language])
  const current = typed?.value === value ? typed : splitPhone(value, view)
  function update(country, local) {
    const number = local.trim()
    const next = !number || number.startsWith('+') || !codes[country] ? number
      : codes[country] + number.replace(/^0/, '')
    setTyped({ country, local, value: next })
    onChange(next)
  }
  function type(raw) {
    if (raw.trimStart().startsWith('+')) {
      const next = splitPhone(raw.trimStart(), view, current.country)
      if (next.country) return update(next.country, next.local)
      return update('', raw)
    }
    update(current.country, raw)
  }
  return <div data-phone-input="">
    <Choice label={t('form.dialing')} value={current.country} options={options}
      empty={t('form.dialing')} searchAfter={0} searchLabel={t('ws.settings.address.countrySearch')}
      noMatch={t('ws.settings.noMatch')} disabled={disabled} onChange={country => update(country, current.local)} />
    <Field {...props} label={label} value={typed?.value === value ? current.local : grouped(current.local)}
      type="tel" inputMode="tel" autoComplete="tel" readOnly={disabled} maxLength={maxLength}
      onChange={e => type(e.target.value)} />
  </div>
}
