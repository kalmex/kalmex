// Who a text or a mail is for, and whatever else it leaves open ("Hi [Client name],", "[due date]", a draft that goes to nobody yet).
// On a draft each is a row with one text box: a click shows what Kalmex knows under it, typing narrows the list or is the value itself
// (owner, 28 Dec 2026: "one window, one text box, initial suggested email and i can click on it to scroll other emails"). In the lines of an
// answer the same choice opens from the word. What is chosen stands in the text, in what is copied and in the name of the PDF or JPG, and is
// kept with the answer or the draft (`id`), so the same text can be saved for one customer after another.
import { createContext, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, Field, Hint, Icon, Popover } from '@kalmex/ui/react'
import { Button, Menu, MenuItem, Stack, WordSpots } from '../../lib/kit.js'
import { useChatStore, useKept } from './chatKeep.js'
import { BRACKETS, SPOT, hasSpot, isAddress, isLetter, isPlace, known, picked, placeName, suggested } from './clientText.js'
import { keptDraft } from '../../lib/connectFromChat.js'

const Client = createContext({ client: null, setClient: () => {}, backend: null })
export const useClient = () => useContext(Client)

const SPOTS = { pattern: SPOT, draw: (word, key) => <ClientPick key={key} /> }
const LETTER = { pattern: BRACKETS, draw: (word, key) => hasSpot(word) ? <ClientPick key={key} /> : isPlace(word) ? <PlacePick key={key} raw={word} /> : word }

const JOIN = String.fromCharCode(0x2060)              // no sign to see: the comma after the name stays on its line

/** `id`: a new writing of a `draft` has choices of its own, for the ones made before stand in its words. `answer`: the words of an answer or a document. In a letter its places are drawn too; there the same words are one place wherever they stand (`loose`). */
export function ClientScope({ id, draft = id, backend, answer = '', children }) {
  const [client, setClient] = useKept('client:' + id, () => keptDraft(draft)?.client || null)
  const letter = useMemo(() => isLetter(answer), [answer])
  const value = useMemo(() => ({ client: letter ? { ...client, loose: true } : client, setClient, backend }), [client, setClient, backend, letter])
  return <Client.Provider value={value}><WordSpots.Provider value={!backend ? null : letter ? LETTER : SPOTS}>{children}</WordSpots.Provider></Client.Provider>
}

// ------------------------------------------------------------------ what Kalmex knows

const read = async (backend, path, signal) => {
  const response = await backend.request(path, { signal }).catch(() => null)
  return response?.ok ? response.json().catch(() => null) : null
}

const customersOf = (backend, q, signal) => read(backend, '/customers?' + new URLSearchParams({ q, kind: '', recent: false }), signal).then(page => page?.customers || [])
const peopleOf = (backend, q, signal) => read(backend, '/brain/v2/people?' + new URLSearchParams({ q }), signal).then(page => ({ people: page?.people || [], mailboxes: page?.mailboxes || [] }))

// Everybody known is read once for a person and their business (the chat's store is theirs) and again after two minutes: the list is there
// before it is opened, and does not grow under the pointer.
const lists = new WeakMap()
const FRESH = 120_000
function everybody(owner, backend) {
  const have = lists.get(owner)
  if (have && Date.now() - have.at < FRESH) return have.list
  const list = Promise.all([customersOf(backend, ''), peopleOf(backend, '')]).then(([customers, mail]) => ({ customers, ...mail }))
  lists.set(owner, { at: Date.now(), list })
  return list
}

/** { customers, people, mailboxes }: everybody, or with `said` those the server finds by it as well (the list holds only the newest). null: not read yet. */
export function useEverybody(said = '', wanted = true) {
  const { backend } = useClient()
  const store = useChatStore()
  const [all, setAll] = useState(null)
  const [found, setFound] = useState(null)
  useEffect(() => {
    if (!backend || !wanted) return undefined
    let here = true
    everybody(store || backend, backend).then(list => here && setAll(list))
    return () => { here = false }
  }, [backend, store, wanted])
  const words = said.trim()
  useEffect(() => {
    setFound(null)
    if (!backend || words.length < 3) return undefined
    const controller = new AbortController()
    const timer = setTimeout(() => Promise.all([customersOf(backend, words, controller.signal), peopleOf(backend, words, controller.signal)])
      .then(([customers, mail]) => { if (!controller.signal.aborted) setFound({ customers, people: mail.people }) }), 250)
    return () => { clearTimeout(timer); controller.abort() }
  }, [backend, words])
  return useMemo(() => all && { mailboxes: all.mailboxes, customers: [...all.customers, ...(found?.customers || []).filter(c => !all.customers.some(o => o.id === c.id))],
    people: [...all.people, ...(found?.people || []).filter(p => !all.people.some(o => o.email.toLowerCase() === p.email.toLowerCase()))] }, [all, found])
}

/** A draft for nobody yet begins with the likely one: whom its words or the request name, else the first of the list. Nothing goes out before
 *  the person sent it with that address in front of them. `to`: known already, then only the name is looked for; `unsure`: made up by the AI, it seems. */
export function useSuggestion({ to = '', from = '', words = '', unsure = false, wanted }) {
  const { client, setClient } = useClient()
  const all = useEverybody('', wanted)
  const open = wanted && !client?.email && !client?.name && !client?.own?.email && !client?.own?.name
  useEffect(() => {
    const one = open && all && suggested(all.customers, all.people, { to, own: [from, ...all.mailboxes], words, unsure })
    if (one) setClient(now => ({ ...picked(now, one, 'email'), ...(to && !unsure ? { email: undefined } : {}), suggested: true }))
  }, [open, all, to, from, words, unsure, setClient])
}

function useOptions(place, hebrew, wanted) {
  const { backend } = useClient()
  const [options, setOptions] = useState(null)             // null: not read yet; [] also when they could not be read
  useEffect(() => {
    if (!backend || !wanted) return undefined
    const controller = new AbortController()
    read(backend, '/brain/v2/places?' + new URLSearchParams({ q: place, lang: hebrew ? 'he' : 'en' }), controller.signal)
      .then(page => { if (!controller.signal.aborted) setOptions(page?.options || []) })
    return () => controller.abort()
  }, [backend, place, hebrew, wanted])
  return options
}
const fitting = (options, said) => {
  const words = said.trim().toLowerCase().split(/\s+/).filter(Boolean)
  return (options || []).filter(o => words.every(w => `${o.value} ${o.note}`.toLowerCase().includes(w)))
}

// ------------------------------------------------------------------ the list, and the box over it

const personRow = (row, kind, onRow) => ({ key: row.key, icon: row.customer ? 'person' : 'mail', main: row.name || row.email, note: row.note, value: row[kind], pick: () => onRow(row) })

function Rows({ label, rows, value, loading, children }) {
  const { t } = useTranslation()
  return <div className="cb-options"><Menu label={label}>
    {rows.map(row => <MenuItem key={row.key} icon={row.icon} data-row="" pressed={!!value && row.value === value} note={row.note ? <Data of="person">{row.note}</Data> : undefined} onClick={row.pick}>
      <Data of="person">{row.main}</Data></MenuItem>)}
    {loading && <Hint>{t('hud.chat2.loading')}</Hint>}
    {children}
  </Menu></div>
}

/** One text box with its list. `onText(words, end)`: what is typed is the value; `end`: the person left it. `rows(said)`: what fits. */
function Box({ label, hint, value, rows, loading, onText, onSaid, testid, fixed = false, disabled = false, children }) {
  const frame = useRef(null), input = useRef(null), id = useId()
  const [typed, setTyped] = useState(null)                  // null: the value itself stands there
  const [open, setOpen] = useState(false)
  const list = rows(typed ?? '')
  const show = open && (list.length > 0 || loading || !!children)
  const type = words => { setTyped(words); setOpen(true); onSaid?.(words); onText(words.trim(), false) }
  const done = () => { setOpen(false); if (fixed) return; onSaid?.(''); if (typed !== null) onText(typed.trim(), true); if (typed === null || typed.trim() === value) setTyped(null) }
  const chosen = row => ({ ...row, pick: () => { row.pick(); setTyped(null); setOpen(false); onSaid?.(''); input.current?.focus({ preventScroll: true }) } })
  const keys = e => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      if (!show) setOpen(true)
      else document.getElementById(id)?.querySelector('.k-menu__item')?.focus()
    } else if (fixed && ['Enter', ' '].includes(e.key)) {
      e.preventDefault()
      setOpen(true)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      if (show && typed && !value && list.length) chosen(list[0]).pick()          // no address yet: the first that fits
      else done()
    }
  }
  const press = e => {
    if (!frame.current?.contains(e.target)) return          // a press in the list comes through here too
    if (disabled) return
    if (typed === null && !fixed) input.current?.select()
    setOpen(true)
  }
  const away = () => { setOpen(false); if (document.activeElement?.closest('[data-k-pop]')) input.current?.focus({ preventScroll: true }) }
  return <span className="cb-box" ref={frame} data-testid={testid} data-fixed={fixed || undefined} onClick={press}>
    <Field ref={input} label={label} placeholder={hint} value={typed ?? value} autoComplete="off" maxLength={500} role="combobox" aria-expanded={show ? 'true' : 'false'}
      aria-controls={show ? id : undefined} aria-autocomplete={fixed ? 'none' : 'list'} readOnly={fixed} disabled={disabled} onChange={e => type(e.target.value)} onKeyDown={keys}
      onBlur={e => { if (!e.relatedTarget?.closest?.('[data-k-pop]')) done() }} />
    <Icon name="down" />
    {show && <Popover side="block" role="group" anchor={frame.current} minWidth={frame.current?.offsetWidth} onClose={away} label={label} data-testid="box-list" id={id}>
      <Rows label={label} rows={list.map(chosen)} value={value} loading={loading && !list.length}>{children?.(row => chosen(row).pick())}</Rows>
    </Popover>}
  </span>
}

/** The mailbox a mail leaves through: one of the connected ones, so nothing is typed. With only one of them there is nothing to choose. */
export function SenderBox({ value, choices, disabled, onPick }) {
  const { t } = useTranslation()
  return choices.length < 2 ? <Data of="business">{value}</Data> : <Box fixed label={t('hud.flow.key.from')} testid="sender-box" value={value} disabled={disabled} onText={() => {}}
    rows={() => choices.map(box => ({ key: box, icon: 'mail', main: box, value: box, pick: () => onPick(box) }))} />
}

/** Whom a mail goes to (`address`), or the name in its words. `now`: the address the mail has already. `onName(next, before)`: for a text that is being changed. */
export function ClientBox({ address = false, now = '', onName }) {
  const { t } = useTranslation()
  const { client, setClient } = useClient()
  const [said, setSaid] = useState('')
  const all = useEverybody(said), before = useRef(null)
  const kind = address ? 'email' : 'name'
  const value = client?.[kind] ?? now
  const put = (one, typed) => {
    const next = { ...picked(client, one, kind, typed), suggested: false }
    if (!address && now && client?.email === undefined) next.email = undefined          // another name in the letter does not send it to somebody else
    setClient(next)
    return next
  }
  return <Box label={t(address ? 'hud.chat2.client.chooseMail' : 'hud.chat2.client.choose')} hint={t(address ? 'hud.chat2.client.findMail' : 'hud.chat2.client.find')} testid={address ? 'client-box-mail' : 'client-box'}
    value={value} loading={!all} onSaid={setSaid}
    rows={words => known(all?.customers, all?.people, words, kind).map(row => personRow(row, kind, one => { const was = (before.current || { client }).client; before.current = null; onName?.(put(one), was) }))}
    onText={(words, end) => {
      before.current ??= { client }
      const next = put({ [kind]: address && !isAddress(words) ? '' : words }, true)
      if (end) { onName?.(next, before.current.client); before.current = null }
    }} />
}

/** What a place is called: "Due date", and "Date 2" for the second one of its line. */
export function placeLabel({ raw, nth }) {
  const words = raw.slice(1, -1).trim(), loud = words === words.toUpperCase()
  const plain = words.split(/\s+/).map(word => loud || word.slice(1) === word.slice(1).toLowerCase() ? word.toLowerCase() : word).join(' ')          // "VAT" stays
  return plain[0].toUpperCase() + plain.slice(1) + (nth > 1 ? ' ' + nth : '')
}

function usePlace(id) {
  const { client, setClient } = useClient()
  const put = said => setClient(now => {
    const { [id]: _, ...others } = now?.places || {}
    return { ...now, places: said === undefined ? others : { ...others, [id]: said } }
  })
  return [client?.places?.[id], put]
}

/** What stands in one open place of a draft (`place.key` in the client's `places`). */
export function PlaceBox({ place, hebrew }) {
  const { t } = useTranslation()
  const [given, put] = usePlace(place.key)
  const options = useOptions(place.place, hebrew, true)
  return <Box label={placeLabel(place)} hint={t(given === '' ? 'hud.chat2.place.skipped' : options?.length ? 'hud.chat2.place.find' : 'hud.chat2.place.type')} testid="place-box" value={given || ''}
    loading={!options} rows={words => fitting(options, words).map(o => ({ key: o.value, main: o.value, note: o.note, value: o.value, pick: () => put(o.value) }))}
    onText={(words, end) => { if (words || !end) put(words || undefined) }}>
    {pick => <MenuItem icon="trash" data-place-skip="" onClick={() => pick({ pick: () => put('') })}>{t('hud.chat2.place.skip')}</MenuItem>}
  </Box>
}

/** The same choice from a word of an answer: the word, and the box with its list in one panel. */
function Pick({ value, words, name, label, hint, testid, rows, loading, onSaid, onText, fits = () => true, children }) {
  const { t } = useTranslation()
  const anchor = useRef(null)
  const [open, setOpen] = useState(false)
  const [typed, setTyped] = useState('')
  const say = said => { setTyped(said); onSaid?.(said) }
  const close = () => { setOpen(false); say(''); anchor.current?.focus?.({ preventScroll: true }) }
  const list = open ? rows(typed) : [], own = typed.trim() && fits(typed.trim())
  const use = () => { onText(typed.trim()); close() }
  return <span className="cb-client">
    <Button ref={anchor} variant="link" data-testid={testid} aria-haspopup="dialog" aria-expanded={open ? 'true' : 'false'} aria-label={name} onClick={() => open ? close() : setOpen(true)}>
      <Data of={value ? 'person' : 'business'}>{value || words}</Data><Icon name="down" />{JOIN}</Button>
    {open && <Popover side="block" anchor={anchor.current} minWidth={280} onClose={close} label={label} data-testid="box-list"><Stack>
      <Field type="search" label={hint} placeholder={hint} value={typed} autoComplete="off" maxLength={500} onChange={e => say(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && own) { e.preventDefault(); use() } }} />
      <Rows label={label} rows={list.map(row => ({ ...row, pick: () => { row.pick(); close() } }))} value={value} loading={loading && !list.length}>
        {own && !list.some(row => row.value.toLowerCase() === typed.trim().toLowerCase()) && <MenuItem icon="check" data-own="" onClick={use}>{t('hud.chat2.client.use', { value: typed.trim() })}</MenuItem>}
        {children?.(close)}
      </Rows>
    </Stack></Popover>}
  </span>
}

function ClientPick() {
  const { t } = useTranslation()
  const { client, setClient } = useClient()
  const [said, setSaid] = useState('')
  const all = useEverybody(said)
  const label = t('hud.chat2.client.choose'), value = client?.name || ''
  const put = (one, typed) => setClient(picked(client, one, 'name', typed))
  return <Pick value={value} words={label} label={label} hint={t('hud.chat2.client.find')} testid="client-pick" name={value ? t('hud.chat2.client.of', { value }) : undefined}
    rows={words => known(all?.customers, all?.people, words, 'name').map(row => personRow(row, 'name', put))} loading={!all} onSaid={setSaid} onText={words => put({ name: words }, true)} />
}

function PlacePick({ raw }) {
  const { t } = useTranslation()
  const place = placeName(raw), [given, put] = usePlace(place), label = placeLabel({ raw })
  const options = useOptions(place, /[\u0590-\u05ff]/.test(raw), true)
  const value = given === '' ? t('hud.chat2.place.skipped') : given || ''
  return <Pick value={value} words={label} label={label} hint={t(options?.length ? 'hud.chat2.place.find' : 'hud.chat2.place.type')} testid="place-pick" name={value ? t('hud.chat2.place.of', { place: label, value }) : undefined}
    rows={words => fitting(options, words).map(o => ({ key: o.value, main: o.value, note: o.note, value: o.value, pick: () => put(o.value) }))} loading={!options} onText={put}>
    {close => <MenuItem icon="trash" data-place-skip="" onClick={() => { put(''); close() }}>{t('hud.chat2.place.skip')}</MenuItem>}
  </Pick>
}
