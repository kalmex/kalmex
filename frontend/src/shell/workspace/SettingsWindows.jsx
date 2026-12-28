import { countryChoices, IssueRow, PhoneField, useFieldIssue } from './FormFields.jsx'
// The open business's Settings (feature 1.3, build S08; redesigned for feedback items 40-44): a compact
// list of categories, each opening its own panel with only its fields and a Back arrow.
//   Business profile   name, what the business does, industry (a searchable list), the postal address in its country's format, phone,
//                      e-mail, website, legal name, tax id
//   Region and money   location, the business's currency (totals and reports use it), the language Kalmex
//                      writes to customers and reports in, the first day of the week
//   Connections        one row per service (Gmail and Calendar, LinkedIn, Facebook, Instagram, phone and
//                      messaging): a state and one Connect or Manage button; no raw token or id fields
//   AI keys            one row per provider: name, state (Set ...1234 or Not set), Add key or Replace;
//                      a key goes encrypted into this business's vault and is never shown again
//   Advanced           only with the flag `advanced_settings` (off for customers): every raw connection
//                      setting of the old owner setup (addresses, ids, tokens) and who receives the reports
// Every panel is a form of kit form rows (a fixed label column, one control column); every choice is one
// dropdown; one sticky Save bar per panel, shown only when something changed. Deleting a business is not
// here: it lives beside the business in the Businesses window's switcher. Every member reads the settings;
// only owners and admins change them (the backend and the database check it again; this only decides which
// controls show). Every request goes through the shell's backend client.
import { KEY_PAGES, PROVIDERS } from '../selfHost/setupClient.js'
import { refusal, refusalOf } from '../backend/refusal.js'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DoneLight, Data, Window, Chip, Button, Stack, Actions, Field, Note, Menu, MenuItem, MenuFold, FormRow, Choice, Dialog, DocumentLink, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { PictureField } from '../../hud/chat2/UserPicture.jsx'
import BrainStats from './BrainStats.jsx'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { LanguageChoice, Problems } from '../ui/pieces.jsx'
import { markOf } from './marks.js'
import { applySettings } from './settingsClient.js'
import { browserHints, countryZones, currencyOf, detectPlace, mainZone, pickerZone, resolvePlace, zoneCity } from './regions.js'
import { currencyRows as rowsOf } from './currencyRows.js'
import { ADDRESS_FIELDS, addressProblems, addressRows, cleanAddress, postalWord, regionWord } from './addresses.js'
import { useFlag } from '../../hooks/useFlag.js'
import { useLive } from '../../live/useLive.js'
import { useFormExit } from './business-profile/useFormExit.jsx'
import { BusinessProfileWindow } from './business-profile/BusinessProfileWindow.jsx'
import { CustomersWindow } from './business-profile/CustomersWindow.jsx'
import { useKeptDraft, usePlaceState, usePlaces } from '../places/Places.jsx'
import { partsOf } from '../places/places.js'

const PROFILE = ['about', 'industry', 'team_size', 'phone', 'email', 'website', 'legal_name', 'tax_id']
// the team sizes the business chooses from (the stored keys; the server holds the same list)
export const TEAM_SIZES = ['just_me', '2_5', '6_20', '21_50', 'over_50']
// what a business does: a searchable list (its keys are what is stored; "other" keeps any text already there)
// the address fields' own names (the need lines of the same family are refusals, chosen only by the shared selection)
const FIELD_WORDS = { street: 'ws.settings.address.street', unit: 'ws.settings.address.unit', city: 'ws.settings.address.city',
  country: 'ws.settings.address.country' }

export const INDUSTRIES = ['accounting', 'advertising', 'agriculture', 'architecture', 'automotive', 'beauty', 'construction', 'consulting',
  'design', 'education', 'engineering', 'events', 'fashion', 'finance', 'fitness', 'food', 'health', 'hospitality', 'insurance', 'it',
  'law', 'logistics', 'manufacturing', 'marketing', 'media', 'nonprofit', 'photography', 'real_estate', 'retail', 'software', 'tourism',
  'trades', 'transport', 'wholesale',
  'clinics', 'dental', 'mental_health', 'physiotherapy', 'optometry', 'pharmacy',
  'veterinary', 'home_care', 'nutrition', 'bookkeeping', 'tax_services', 'recruitment',
  'translation', 'interior_design', 'graphic_design', 'surveying', 'electrical', 'plumbing',
  'hvac', 'carpentry', 'painting', 'roofing', 'landscaping', 'cleaning',
  'pest_control', 'security_services', 'property_management', 'ecommerce', 'groceries', 'home_goods',
  'electronics', 'jewelry', 'florists', 'pet_services', 'restaurants', 'cafes',
  'bakeries', 'catering', 'hotels', 'tour_guides', 'hair_salons', 'spas',
  'sports_clubs', 'personal_training', 'yoga', 'tutoring', 'childcare', 'vocational_training',
  'coaching', 'music_lessons', 'event_venues', 'video_production', 'publishing', 'public_relations',
  'web_development', 'cybersecurity', 'telecom', 'food_manufacturing', 'metalwork', 'textiles',
  'printing', 'warehousing', 'courier', 'moving', 'fishing', 'renewable_energy',
  'auto_repair', 'vehicle_rental', 'recycling',
  'other']
// the services a customer connects (feedback item 42): the catalog groups each one holds

/** A stored key's last four characters (the backend sends them as "...a1b2"). */
export const lastFour = (hint) => String(hint || '').replace(/^[.\s]+/, '')

/** The sticky Save bar of a panel: only when something changed; "Saved" for a moment after a save. */
function SaveBar({ dirty, busy, saved, onDiscard }) {
  const { t } = useTranslation()
  if (!dirty && !saved) return null
  return (
    <Actions data-save-bar={dirty ? 'dirty' : 'saved'}>
      <Button variant="main" type="submit" disabled={busy || !dirty} aria-busy={busy ? 'true' : undefined}>
        {busy ? t('ws.settings.saving') : t('ws.settings.saveChanges')}
      </Button>
      {dirty ? <QuietButton disabled={busy} onClick={onDiscard}>{t('ws.settings.discard')}</QuietButton>
        : <DoneLight>{t('ws.settings.savedShort')}</DoneLight>}
    </Actions>
  )
}

/** A draft of a form: what was typed over what was loaded, whether the two differ, and a reset. The typed words are kept
 *  with the open place (`typed`, for useFormExit); someone who may no longer change the form sees only what is saved. */
function useDraft(loaded, canChange) {
  const kept = useKeptDraft()
  const [edits, setEdits] = useState(kept.before || {})
  const [saved, setSaved] = useState(false)
  const draft = canChange ? { ...loaded, ...edits } : loaded
  const setDraft = (change) => setEdits((e) => Object.fromEntries(Object.entries(change({ ...loaded, ...e }))
    .filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(loaded[key]))))
  const set = (key, value) => { setSaved(false); setDraft((d) => ({ ...d, [key]: value })) }
  const dirty = JSON.stringify(draft) !== JSON.stringify(loaded)
  return { draft, set, setDraft, dirty, discard: () => { setEdits({}); setSaved(false) },
    saved, setSaved: (on) => { if (on) setEdits({}); setSaved(on) }, typed: { draft: kept, words: canChange ? edits : null } }
}

function ProfilePanel({ view, canChange, onSaved, onBack, onClose }) {
  const { t, i18n } = useTranslation()
  const { workspace, settings: client, client: businesses } = useWorkspace()
  const [savedName, setSavedName] = useState(null)
  const loaded = useMemo(() => {
    const b = (view && view.settings && view.settings.business) || {}
    const out = { name: savedName ?? workspace?.name ?? '' }
    for (const k of PROFILE) out[k] = String(b[k] || '')
    // the postal address, structured; a business without one starts in its Region and money country
    const a = (view && view.settings && view.settings.address) || {}
    for (const k of ADDRESS_FIELDS) out[`address_${k}`] = String(a[k] || '')
    if (!out.address_country) out.address_country = String((view && view.settings && view.settings.country) || '')
    return out
  }, [view, workspace?.name, savedName])
  const { draft, set, dirty, discard, saved, setSaved, typed } = useDraft(loaded, canChange)
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState(false)
  // The Save bar takes space on the first change. Keep the field being edited in view.
  useEffect(() => {
    if (!dirty) return
    const active = document.activeElement
    if (active?.closest('[data-settings-panel="profile"]')) {
      const frame = requestAnimationFrame(() => active.closest('.k-formrow')?.scrollIntoView({ block: 'nearest' }))
      return () => cancelAnimationFrame(frame)
    }
  }, [dirty])
  const issue = useFieldIssue(t, PROFILE, `ws.settings.business.`)
  const industries = useMemo(() => INDUSTRIES.map((k) => ({ value: k, label: t(`ws.industry.${k}`), words: k })), [t])
  const countryRows = countryChoices(view, i18n.language)
  const address = () => {
    const fields = cleanAddress(Object.fromEntries(ADDRESS_FIELDS.map(k => [k, draft[`address_${k}`]])))
    return Object.keys(fields).some(key => key !== 'country') ? fields : {}
  }
  const teamSizes = TEAM_SIZES.map((k) => ({ value: k, label: t(`ws.settings.teamSize.${k}`) }))
  const industryOptions = draft.industry && !INDUSTRIES.includes(draft.industry) ? [{ value: draft.industry, label: draft.industry }, ...industries] : industries
  async function save(e) {
    e?.preventDefault()
    if (busy || !canChange || !dirty) return false
    if (!draft.name.trim()) { document.querySelector('[name=business-name]')?.focus(); setProblems([refusal(t, 'ws.gate.nameMissing')]); return }
    // gentle: city and country only once any part of the address is filled in
    const missing = addressProblems(address())
    if (missing.length) {
      document.querySelector('[name=address-' + missing[0] + '], [data-choice=address-' + missing[0] + '] button')?.focus()
      setProblems(missing.map((k) => refusal(t, `ws.settings.address.need.${k}`))); return }
    issue.clear(); setBusy(true); setProblems([])
    try {
      const business = {}
      for (const k of PROFILE) business[k] = draft[k].trim()
      const v = await client.saveSettings({ business, address: address() })
      if (draft.name.trim() !== loaded.name) {
        await businesses.rename(draft.name)
        setSavedName(draft.name.trim())
      }
      onSaved(v); setSaved(true); return true
    } catch (err) { if (!issue.show(err)) setProblems([refusalOf(t, err, 'refusal.fallback.businessSettings')]) } finally { setBusy(false) }
  }
  const row = (key, extra = {}) => (
    <IssueRow key={key} issue={issue} field={key} label={t(`ws.settings.business.${key}`)}>
      <Field aria-invalid={issue.invalid(key)} aria-describedby={issue.invalid(key) ? 'issue-' + key : undefined} label={t(`ws.settings.business.${key}`)} name={`business-${key}`} value={draft[key]} disabled={!canChange || busy} onChange={(e) => { issue.clear(); set(key, e.target.value) }} {...extra} />
    </IssueRow>
  )
  const fieldName = (key) => (key === 'region' ? t(`ws.settings.address.region.${regionWord(draft.address_country) || 'region'}`)
    : key === 'postal_code' ? t(`ws.settings.address.postal.${postalWord(draft.address_country)}`) : t(FIELD_WORDS[key]))
  const AUTO = { street: 'address-line1', unit: 'address-line2', city: 'address-level2', region: 'address-level1', postal_code: 'postal-code' }
  const addressInput = (key) => (
    <Field key={key} label={fieldName(key)} name={`address-${key}`} value={draft[`address_${key}`]} disabled={!canChange || busy} autoComplete={AUTO[key]}
      placeholder={key === 'city' || key === 'postal_code' ? fieldName(key) : undefined} onChange={(e) => set(`address_${key}`, e.target.value)} />
  )
  // the country's own order: street and unit, then city and postal code side by side in one row (in the order
  // that country writes them; under each other on a phone), the region where the country uses one, the country last
  const rows = addressRows(draft.address_country)
  const pair = rows.filter((k) => k === 'city' || k === 'postal_code')
  const pairLabel = t(`ws.settings.address.pair.${pair[0] === 'city' ? `city_${postalWord(draft.address_country)}` : 'postal_city'}`)
  const addressBlock = rows.filter((k) => k !== pair[1]).map((k) => {
    if (k === pair[0]) return <FormRow key="pair" label={pairLabel} split={pair[0] === 'city' ? true : 'end'} data-address="city-postal" note={draft.name.trim() && addressProblems(address()).includes('city') && <Problems items={problems.slice(0, 1)} />}>{pair.map(addressInput)}</FormRow>
    if (k === 'country') {
      return (
        <FormRow key={k} label={fieldName(k)} data-address={k} note={addressProblems(address()).includes('country') && <Problems items={problems.slice(-1)} />}>
          <Choice label={fieldName(k)} value={draft.address_country} options={countryRows} onChange={(v) => set('address_country', v)} disabled={!canChange}
            empty={t('ws.settings.notSet')} searchAfter={0} searchLabel={t('ws.settings.address.countrySearch')} noMatch={t('ws.settings.noMatch')}
            more={(n) => t('ws.settings.more', { count: n })} data-choice="address-country" />
        </FormRow>
      )
    }
    return <FormRow key={k} label={fieldName(k)} data-address={k}>{addressInput(k)}</FormRow>
  })
  const exit = useFormExit(canChange && dirty, busy, save, onClose, onBack, typed)
  return (
    <Window id="settings-profile" title={t('businessProfile.basics')} onBack={exit.back} onClose={exit.close}>
      {exit.prompt}
      <form noValidate aria-label={t('ws.settings.cat.profile')} onSubmit={save} data-settings-panel="profile">
        <Stack data-profile-fields="">
          <FormRow label={t('ws.settings.name')} note={!draft.name.trim() && <Problems items={problems.slice(0, 1)} />}>
            <Field label={t('ws.settings.name')} name="business-name" value={draft.name} disabled={!canChange || busy} onChange={(e) => set('name', e.target.value)} />
          </FormRow>
          {row('about')}
          <FormRow label={t('ws.settings.business.industry')}>
            <Choice label={t('ws.settings.business.industry')} value={draft.industry} options={industryOptions} onChange={(v) => set('industry', v)}
              disabled={!canChange || busy} empty={t('ws.settings.notSet')} searchLabel={t('ws.settings.industrySearch')} noMatch={t('ws.settings.noMatch')} more={(n) => t('ws.settings.more', { count: n })} data-choice="industry" />
          </FormRow>
          <FormRow label={t('ws.settings.business.team_size')}>
            <Choice label={t('ws.settings.business.team_size')} value={draft.team_size} options={teamSizes} onChange={(v) => set('team_size', v)}
              disabled={!canChange || busy} empty={t('ws.settings.notSet')} data-choice="team-size" />
          </FormRow>
          {addressBlock}
          <IssueRow issue={issue} field="phone" label={t('ws.settings.business.phone')}>
            <PhoneField view={view} label={t('ws.settings.business.phone')} name="business-phone" maxLength={40}
              value={draft.phone} disabled={!canChange || busy} aria-invalid={issue.invalid('phone')} aria-describedby={issue.invalid('phone') ? 'issue-phone' : undefined}
              onChange={value => { issue.clear(); set('phone', value) }} />
          </IssueRow>
          {row('email', { type: 'email', autoComplete: 'email', inputMode: 'email' })}
          {row('website', { type: 'url', autoComplete: 'url', inputMode: 'url' })}
          {row('legal_name', { autoComplete: 'organization' })}
          {row('tax_id')}
          <Problems items={problems} />
        </Stack>
        {canChange ? <SaveBar dirty={dirty} busy={busy} saved={saved} onDiscard={() => { discard(); issue.clear(); setProblems([]) }} /> : null}
      </form>
    </Window>
  )
}

function RegionCityChoice({ country, city, client, onChange, t }) {
  const [query, setQuery] = useState('')
  const [results, setResults] = useState([])
  const term = query.trim()
  useEffect(() => {
    if (term.length < 2) return undefined
    const controller = new AbortController()
    const timer = setTimeout(() => {
      client.searchRegionCities(country, term, controller.signal)
        .then((response) => { if (!controller.signal.aborted) setResults(response.cities || []) })
        .catch(() => { if (!controller.signal.aborted) setResults([]) })
    }, 250)
    return () => { clearTimeout(timer); controller.abort() }
  }, [client, country, term])
  const choices = new Map((city ? [city, ...results] : results).map((item) => [item.id, item]))
  const options = [{ value: '', label: t('ws.settings.placeCityNone') },
    ...Array.from(choices.values(), (item) => ({
      value: item.id,
      label: `${[item.name, item.area].filter(Boolean).join(t('ws.settings.placeSeparator'))}`,
      data: 'business',
    }))]
  return <>
    <FormRow label={t('ws.settings.placeCitySearch')}>
      <Field type="search" label={t('ws.settings.placeCitySearch')} value={query} autoComplete="off" maxLength={120}
        onChange={(event) => { setResults([]); setQuery(event.target.value) }} data-city-search="" />
    </FormRow>
    <FormRow label={t('ws.settings.placeCity')}>
      <Choice label={t('ws.settings.placeCity')} value={city?.id || ''} options={options}
        onChange={(id) => onChange(choices.get(id) || null)} data-choice="place-city" data-wrap-value="" />
    </FormRow>
  </>
}

function RegionPanel({ view, canChange, onSaved, onBack, onClose }) {
  const { t, i18n } = useTranslation()
  const { settings: client } = useWorkspace()
  const lang = i18n.language
  const device = useMemo(() => browserHints(), [])
  const detected = useMemo(() => detectPlace(device), [device])
  const [dismissed, setDismissed] = useState(false)
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState(false)
  const [editing, setEditing] = usePlaceState('editing', false)
  const options = view?.options
  const loaded = useMemo(() => {
    const s = view?.settings || {}
    const country = options?.countries?.includes(s.country) ? s.country : ''
    return { timezone: s.timezone || '', country, currency: s.currency,
      language: s.language || 'en', week_start: s.week_start || 'monday', weekChosen: false,
      region_city: s.region_city || null }
  }, [view, options])
  const { draft, set, setDraft, dirty, discard, saved, setSaved, typed } = useDraft(loaded, canChange)
  const manualWeek = !!view?.settings?.week_start_manual
  const firstDay = (country) => options?.country_week_starts?.[country] || options?.defaults?.week_start || 'monday'
  const neutral = options?.defaults?.timezone
  const unset = !loaded.country && (!loaded.timezone || loaded.timezone === neutral)
  const suggest = unset && !dismissed && !!detected.zone && draft.timezone === loaded.timezone && !draft.country
  const place = suggest
    ? { country: options?.countries?.includes(detected.country) ? detected.country : '', zone: detected.zone }
    : resolvePlace(draft.country, draft.timezone === neutral && !draft.country ? '' : draft.timezone)
  const value = {
    currency: suggest && !view?.settings?.saved && draft.currency === loaded.currency
      ? currencyOf(place.country) || draft.currency : draft.currency,
    week: suggest && !manualWeek && !draft.weekChosen ? firstDay(place.country) : draft.week_start,
  }
  const zones = countryZones(place.country)
  const zoneName = (zone) => zone === neutral ? t('ws.settings.notSet')
    : t(`zone.${zone}`, { defaultValue: zoneCity(zone) })
  const countryRows = useMemo(() => countryChoices(view, lang), [view, lang])
  const pickerCurrent = pickerZone(place.zone)
  const zoneList = pickerCurrent && !zones.includes(pickerCurrent) ? [pickerCurrent, ...zones] : zones
  const zoneRows = zoneList.map((z) => ({ value: z, label: zoneName(z), words: z }))
  const shownCountry = countryRows.find((row) => row.value === place.country)?.label

  const localCity = draft.region_city?.name
  const cityLabel = localCity && localCity.toLowerCase() !== zoneCity(place.zone).toLowerCase() ? localCity : ''
  const placeCountry = [shownCountry, cityLabel].filter(Boolean).join(t('ws.settings.placeSeparator'))
  const line = placeCountry
  const placeWords = suggest && line ? t('ws.settings.placeDetected', { place: line }) : ''
  const placeLine = placeWords || line
  const pickCountry = (code) => {
    const available = countryZones(code)
    const own = detected.country === code && available.includes(pickerZone(detected.zone)) ? detected.zone : mainZone(code)
    setDraft((d) => ({ ...d, country: code, timezone: own || neutral,
      region_city: code === d.country ? d.region_city : null,
      currency: currencyOf(code) || d.currency, week_start: manualWeek || d.weekChosen ? d.week_start : firstDay(code) }))
  }
  const pickCity = (city) => {
    setDraft((d) => ({ ...d, region_city: city, country: place.country, currency: value.currency, week_start: value.week,
      timezone: city?.timezone || place.zone,
    }))
  }
  const currencyRows = useMemo(() => rowsOf(options?.currencies || [], lang, t), [options, lang, t])
  const weekRows = (options?.week_starts || []).map((w) => ({ value: w, label: t(`ws.settings.week.${w}`) }))
  const saveable = dirty || suggest
  const reset = () => { discard(); setDismissed(true) }
  async function save(e) {
    e?.preventDefault()
    if (busy || !saveable || !canChange) return
    setBusy(true)
    setProblems([])
    try {
      // The Region form uses the business currency for reports.
      const changes = { report_currency: null }
      if (place.zone && (place.zone !== loaded.timezone || place.country !== loaded.country)) changes.timezone = place.zone
      if (draft.region_city?.id !== loaded.region_city?.id) changes.region_city = draft.region_city
      if (place.country !== loaded.country) changes.country = place.country || null
      if (value.currency !== loaded.currency) changes.currency = value.currency
      if (draft.language !== loaded.language) changes.language = draft.language
      if (draft.weekChosen) changes.week_start = draft.week_start
      const v = await client.saveRegionSettings(changes)
      applySettings(v); onSaved(v); setSaved(true); setEditing(false); return true
    } catch (err) { setProblems([refusalOf(t, err, 'refusal.fallback.regionSettings')]) } finally { setBusy(false) }
  }
  const exit = useFormExit(canChange && dirty, busy, save, onClose, onBack, typed)
  return (
    <Window id="settings-region" title={t('ws.settings.cat.region')} onBack={exit.back} onClose={exit.close}>
      {exit.prompt}
      <form noValidate aria-label={t('ws.settings.cat.region')} onSubmit={save} data-settings-panel="region">
        <Menu label={t('ws.settings.place')}>
          <MenuItem icon="place" data-place="line" data-wrap-name="" go={canChange}
            onClick={canChange ? () => setEditing(!editing) : undefined}
            aria-expanded={canChange ? editing : undefined} data-place-change={canChange ? '' : undefined}
            note={canChange ? t(placeLine ? 'ws.settings.placeChange' : 'ws.settings.placePick') : null}>
            <span data-place-text="" data-wrap-value="">{placeWords || (placeCountry
              ? <Data of="business">{placeCountry}</Data> : t('ws.settings.placeUnset'))}</span>
          </MenuItem>
        </Menu>
        {editing && canChange ? (
          <>
            <FormRow label={t('ws.settings.placeCountry')} id="region-place-country">
              <Choice label={t('ws.settings.placeCountry')} value={place.country} options={countryRows} onChange={pickCountry}
                empty={t('ws.settings.notSet')} searchAfter={0} searchLabel={t('ws.settings.placeCountrySearch')} noMatch={t('ws.settings.noMatch')}
                more={(n) => t('ws.settings.placeCountryMore', { count: n })} data-choice="place-country" />
            </FormRow>
            {zoneRows.length > 1 ? (
              <FormRow label={t('ws.settings.placeZone')}>
                <Choice label={t('ws.settings.placeZone')} value={pickerCurrent} options={zoneRows} onChange={(z) => setDraft((d) => ({
                    ...d, timezone: z, country: place.country,
                    region_city: d.region_city?.timezone === z ? d.region_city : null,
                    currency: value.currency, week_start: value.week,
                  }))}
                  empty={t('ws.settings.notSet')} noMatch={t('ws.settings.noMatch')} more={(n) => t('ws.settings.more', { count: n })} data-choice="place-zone" />
              </FormRow>
            ) : null}
            {place.country ? <RegionCityChoice key={place.country} country={place.country} city={draft.region_city}
              client={client} onChange={pickCity} t={t} /> : null}
          </>
        ) : null}
        <FormRow label={t('ws.settings.currency')}>
          <Choice label={t('ws.settings.currency')} value={value.currency} options={currencyRows} onChange={(v) => set('currency', v)} disabled={!canChange || busy}
            searchAfter={0} searchLabel={t('ws.settings.currencySearch')} noMatch={t('ws.settings.noMatch')} more={(n) => t('ws.settings.more', { count: n })} data-choice="currency" />
        </FormRow>
        <LanguageChoice showSoon={false} label={t('ws.settings.language')} value={draft.language}
          onChange={(v) => set('language', v)} disabled={!canChange || busy} data-choice="language" />
        <FormRow label={t('ws.settings.weekStart')}>
          <Choice label={t('ws.settings.weekStart')} value={value.week} options={weekRows} disabled={!canChange || busy}
            onChange={(v) => setDraft((d) => ({ ...d, week_start: v, weekChosen: true }))} data-choice="week-start" />
        </FormRow>
        <Problems items={problems} />
        {canChange ? <SaveBar dirty={saveable} busy={busy} saved={saved} onDiscard={() => { reset(); setProblems([]) }} /> : null}
      </form>
    </Window>
  )
}

// Keep raw values in the owning panel so collapsing a section never loses input.
// Secret drafts stay in memory and are cleared immediately on successful storage.
function useRawDraft(rowProps) {
  const { t } = useTranslation()
  const [edits, setEdits] = useState({})
  const [saved, setSaved] = useState('')
  const [error, setError] = useState(null)
  function change(item, value) {
    setSaved('')
    setError(null)
    setEdits(current => {
      const next = { ...current }
      if (value === (item.secret ? '' : item.value || '')) delete next[item.name]
      else next[item.name] = { item, value }
      return next
    })
  }
  async function store(name) {
    const { item, value } = edits[name]
    if (item.secret && !value.trim()) {
      setError({ name, empty: true })
      return false
    }
    const ok = await (item.secret ? rowProps.onStore : rowProps.onSave)(name, value.trim())
    if (!ok) {
      setError({ name, empty: false })
      return false
    }
    setEdits(current => {
      const next = { ...current }
      delete next[name]
      return next
    })
    setSaved(name)
    setError(current => current?.name === name ? null : current)
    return true
  }
  // what is kept is only which row failed and why; the refusal itself is made here, at the draw
  const problem = !error ? null : error.empty ? refusal(t, 'form.value') : refusal(t, 'refusal.fallback.connectionSettings')
  const keys = Object.keys(edits)
  async function saveAll() {
    let complete = true
    for (const name of keys) if (!await store(name)) complete = false
    return complete
  }
  return { edits, change, store, error, problem, saved, dirty: !!keys.length, saveAll }
}

function RawRow({ item, canChange, vaultReady, busy, onRemove, raw }) {
  const { t } = useTranslation()
  const label = t(`ws.settings.conn.${item.name}`)
  const value = raw.edits[item.name]?.value ?? (item.secret ? '' : item.value || '')
  const setValue = next => raw.change(item, next)
  const result = raw.error?.name === item.name ? <Problems items={[raw.problem]} />
    : raw.saved === item.name ? <DoneLight>{t('ws.settings.savedShort')}</DoneLight> : null
  const state = !item.set ? 'unset' : item.status === 'needs_reentry' ? 'reentry' : 'set'
  if (item.secret) {
    const status = state === 'reentry' ? <Chip state="failed">{t('ws.settings.key.reentry')}</Chip>
      : state === 'set' && item.value_hint ? t('ws.settings.key.setHint', { hint: lastFour(item.value_hint) }) : t(`ws.settings.key.${state}`)
    if (!canChange || !vaultReady) return <FormRow label={label} data-key={item.name}>{status}</FormRow>
    return (
      <FormRow label={label} data-key={item.name} note={result || status} action={<>
        <Button disabled={!value.trim() || !!busy} onClick={() => raw.store(item.name)}>{busy === `store:${item.name}` ? t('ws.settings.key.storing') : t('ws.settings.key.save')}</Button>
        {item.set ? <Button variant="ghost" disabled={!!busy} onClick={() => onRemove(item.name)}>{busy === `remove:${item.name}` ? t('ws.settings.key.removing') : t('ws.settings.key.remove')}</Button> : null}
      </>}>
        <Field label={t('ws.settings.key.new', { label })} type="password" name={`key-${item.name}`} autoComplete="new-password" disabled={!!busy} value={value} onChange={(e) => setValue(e.target.value)} />
      </FormRow>
    )
  }
  const changed = value !== (item.value || '')
  return (
    <FormRow label={label} data-setting={item.name} note={result} action={canChange && changed
      ? <Button disabled={!!busy} onClick={() => raw.store(item.name)}>{busy === `value:${item.name}` ? t('ws.settings.saving') : t('ws.settings.value.save')}</Button> : null}>
      <Field label={label} name={`setting-${item.name}`} value={value} disabled={!canChange || !!busy} onChange={(e) => setValue(e.target.value)} />
    </FormRow>
  )
}

/** The dialog that stores or replaces one provider's key (and removes it). */
export function KeyDialog({ item, busy, onStore, onRemove, onClose }) {
  const { t } = useTranslation()
  const label = t(`ws.settings.conn.${item.name}`)
  const [value, setValue] = useState('')
  const submit = async () => {
    if (value.trim() && !busy) await onStore(item.name, value.trim())
    // The provider closes the dialog only on confirmed success.
    return false
  }
  const where = Object.keys(PROVIDERS).find((p) => PROVIDERS[p] === item.name)     // where a key of this provider is made
  const exit = useFormExit(!!value, busy, submit, onClose)
  const title = t(item.set ? 'ws.settings.key.replaceOf' : 'ws.settings.key.addOf', { label })
  return (
    <Dialog id={`key-${item.name}`} title={title} onClose={exit.close} data-testid="key-dialog">
      {exit.prompt}
      <form noValidate aria-label={title} onSubmit={(e) => { e.preventDefault(); submit() }}>
        <FormRow label={t('ws.settings.key.field')}>
          <Field label={t('ws.settings.key.new', { label })} type="password" name={`key-${item.name}`} autoComplete="new-password" autoFocus value={value} onChange={(e) => setValue(e.target.value)} />
        </FormRow>
        {where ? <DocumentLink href={'https://' + KEY_PAGES[where]}>{t('ws.settings.key.get')}</DocumentLink> : null}
        <WindowFoot remove={item.set ? { label: t('ws.settings.key.remove'), ask: t('ws.settings.key.ask'), yes: t('ws.settings.key.remove'), no: t('ws.settings.key.keep'),
          onConfirm: () => onRemove(item.name), disabled: !!busy } : undefined}>
          <Button variant="main" type="submit" vanish={false} disabled={!value.trim() || !!busy}>{busy === `store:${item.name}` ? t('ws.settings.key.storing') : t('ws.settings.key.save')}</Button>
        </WindowFoot>
      </form>
    </Dialog>
  )
}

/** The old owner setup, whole, behind the flag: every raw setting by its group, and who receives the reports. */
function AdvancedPanel({ view, conns, canChange, rowProps, onSaved, onBack, onClose }) {
  const { t } = useTranslation()
  const { settings: client } = useWorkspace()
  const loaded = useMemo(() => ({ recipients: ((view && view.settings && view.settings.report_recipients) || []).join(', ') }), [view])
  const { draft, set, dirty, discard, saved, setSaved, typed } = useDraft(loaded, canChange)
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState(false)
  const groups = []
  for (const item of (conns && conns.connections) || []) {
    const g = groups.find((x) => x.name === item.group)
    if (g) g.items.push(item); else groups.push({ name: item.group, items: [item] })
  }
  async function save(e) {
    e?.preventDefault()
    if (busy || !canChange || !dirty) return false
    setBusy(true); setProblems([])
    try { const v = await client.saveSettings({ report_recipients: draft.recipients }); onSaved(v); setSaved(true); return true }
    catch (err) { setProblems([refusalOf(t, err, 'refusal.fallback.reportSettings')]) } finally { setBusy(false) }
  }
  const raw = useRawDraft(rowProps)
  async function saveAll() {
    const reportsSaved = !dirty || await save()
    return await raw.saveAll() && reportsSaved
  }
  const exit = useFormExit(canChange && (dirty || raw.dirty), busy || rowProps.busy, saveAll, onClose, onBack, typed)
  return (
    <Window id="settings-advanced" title={t('ws.settings.cat.advanced')} onBack={exit.back} onClose={exit.close}>
      {exit.prompt}
      <form noValidate aria-label={t('ws.settings.reports')} onSubmit={save} data-settings-panel="advanced">
        <FormRow label={t('ws.settings.recipients')} note={t('ws.settings.recipientsHint')}>
          <Field label={t('ws.settings.recipients')} name="recipients" value={draft.recipients} disabled={!canChange || busy} onChange={(e) => set('recipients', e.target.value)} />
        </FormRow>
        <Problems items={problems} />
        {canChange ? <SaveBar dirty={dirty} busy={busy} saved={saved} onDiscard={() => { discard(); setProblems([]) }} /> : null}
      </form>
      {conns && !groups.length && <Note>{t('ws.settings.noConnections')}</Note>}
      <Menu label={t('ws.settings.cat.advanced')} data-testid="connection-sections">
        {groups.map((g) => (
          <MenuFold key={g.name} id={`raw-${g.name}`} title={t(`ws.settings.connGroup.${g.name}`)} data-section={g.name}>
            {g.items.map((item) => <RawRow raw={raw} key={item.name} item={item} {...rowProps} />)}
          </MenuFold>
        ))}
      </Menu>
    </Window>
  )
}

/** The open business's settings and its profile. `name` is the open place: 'settings' (the list), 'settings:region',
 *  'settings:business-profile' (with a group open: ':pricing'), 'settings:business-profile:customers' (one: ':<id>'). */
export function SettingsWindow({ name = 'settings', connectionsOn = false }) {
  const { t } = useTranslation()
  const { open, onBack, onClose } = usePlaces()
  const { workspace, settings: client } = useWorkspace()
  const advanced = useFlag('advanced_settings')
  const [, asked, group, one] = partsOf(name)
  const [view, setView] = useState(null)
  const [conns, setConns] = useState(null)
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState('')

  const load = useCallback(async () => {
    try {
      setView(await client.settings())
      setConns(await client.connections())
    } catch (e) { setProblems([refusalOf(t, e, 'refusal.fallback.settingsLoad')]) }
  }, [client])
  useEffect(() => { load() }, [load])
  useLive(['connections.keys'], async () => setConns(await client.connections()))      // only the keys: a form being filled in keeps its words

  const canChange = !!(view && view.can_change)
  const cat = asked === 'speed' && view && !canChange ? undefined : asked      // the speed figures are for owners and admins
  const vaultReady = !!(conns && conns.vault && conns.vault.configured)
  async function act(key, fn, done) {
    setBusy(key); setProblems([])
    try { const r = await fn(); if (done) done(r); return true } catch (e) { setProblems([refusalOf(t, e, 'refusal.fallback.connectionSettings')]) } finally { setBusy('') }
  }
  const store = (name, value, done) => act(`store:${name}`, () => client.saveConnections({ [name]: value }), (c) => { setConns(c); if (done) done() })
  const remove = (name, done) => act(`remove:${name}`, () => client.removeConnection(name), () => { load(); if (done) done() })
  const saveValue = (name, value) => act(`value:${name}`, () => client.saveConnections({ [name]: value }), (c) => setConns(c))
  const rowProps = { canChange, vaultReady, busy, onStore: store, onRemove: remove, onSave: saveValue }
  const onSaved = (v) => setView(v)
  if (!workspace) return null
  const panel = { view, conns, canChange, vaultReady, busy, store, remove, rowProps, onSaved, onBack, onClose }
  const go = (place) => () => open(place)
  return (
    <div data-testid="settings-window" data-settings={cat || 'categories'}>
      {(cat === 'speed' || cat === 'region') && !view ? <Window id={`settings-${cat}`} title={t(`ws.settings.cat.${cat}`)} onBack={onBack} onClose={onClose}>
        {!problems.length ? <Note>{t('ws.settings.loading')}</Note> : null}
      </Window>
        : cat === 'speed' ? <BrainStats {...panel} />
        : cat === 'business-profile' && group === 'customers' ? <CustomersWindow settingsView={view} key={workspace.id} id={one} />
        : cat === 'business-profile' ? <BusinessProfileWindow key={`${workspace.id}:${group || ''}`} group={group} onBack={onBack} onClose={onClose} />
        : cat === 'profile' ? <ProfilePanel {...panel} />
        : cat === 'region' ? <RegionPanel {...panel} />
            : cat === 'advanced' ? <AdvancedPanel {...panel} />
                : (
                  <Window id="settings" title={t('ws.settings.title', { name: workspace.name })} short={t('ws.biz.settings')} onBack={onBack} onClose={onClose}>
                    <Problems items={problems} />
                    <PictureField />
                    {view && !canChange ? <Note>{t('ws.settings.readOnly')}</Note> : null}
                    {view === null && !problems.length ? <Note>{t('ws.settings.loading')}</Note> : null}
                    <Menu label={t('ws.settings.categories')} data-testid="settings-categories">
                      {canChange ? <MenuItem icon="models" onClick={go('settings:speed')} data-category="speed">{t('ws.settings.cat.speed')}</MenuItem> : null}
                      <MenuItem icon="place" onClick={go('settings:region')} data-category="region">{t('ws.settings.cat.region')}</MenuItem>
                      {connectionsOn ? <MenuItem icon="link" onClick={go('connections')} data-category="connections">{t('ws.settings.cat.connections')}</MenuItem> : null}
                      <MenuItem icon="models" onClick={go('models')} data-category="models">{t('ws.settings.cat.models')}</MenuItem>
                      <MenuItem icon="lock" data-category="security" onClick={go('security')}>{t('sec.open')}</MenuItem>
                      {advanced.on ? <MenuItem icon="dots" onClick={go('settings:advanced')} data-category="advanced">{t('ws.settings.cat.advanced')}</MenuItem> : null}
                    </Menu>
                  </Window>
                )}
      {cat && problems.length ? <Problems items={problems} /> : null}
    </div>
  )
}
