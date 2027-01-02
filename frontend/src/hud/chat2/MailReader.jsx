import { useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Button, Data, Field, Hint, IconButton, useKalmex } from '@kalmex/ui/react'
import { RequestContext } from './RequestContext.js'
import { Address } from './rows/ActionCards.jsx'
import { cardOf, notesOf, useStored, writingOf } from './rows/DraftCard.jsx'
import { isMine } from './requestState.js'
import { ShareButton } from './rows/Share.jsx'
import { ClientBox, ClientScope, PlaceBox, placeLabel, SenderBox, useClient, useEverybody, useSuggestion } from './ClientName.jsx'
import { edited, filled, hasSpot, placesOf } from './clientText.js'
import { keepDraft, keptDraft, pressedInChat } from '../../lib/connectFromChat.js'
import { usePlaces } from '../../shell/places/Places.jsx'

export function mailOf(action) {
  return ['send_draft', 'save_draft'].includes(action.tool) && action.fields.some(f => f.key === 'text')
}

/** What a mail's card says, each thing once: `name` is the recipient's where the card knows it (a mail that answers theirs),
 *  `outside` who else its words came from, `rows` the parts beside its subject and its text. */
export function letterOf(fields, outside = []) {
  const get = key => String(fields.find(f => f.key === key)?.value ?? '')
  const to = get('to')
  const known = outside.find(who => to && (who === to || who.endsWith(` <${to}>`)))
  const name = known ? known.slice(0, -to.length - 3) : ''
  return { to, name, subject: get('subject'), text: get('text'), outside: outside.filter(who => who !== known),
    rows: fields.filter(f => !['subject', 'text'].includes(f.key)).map(f => (f.key === 'to' && name ? { ...f, name } : f)).sort((a, b) => (b.key === 'from') - (a.key === 'from')) }
}
/** Whether the receiver of a mail can be another one: not of an answer, nor where it goes to several. */
function oneReceiver(letter) { return !/^\s*re\s*:/i.test(letter.subject) && !/[,;]/.test(letter.to) }

/** A recipient or a sender: the name where it is known, and the address, whole on a line where it has room. */
export function Who({ name, children }) {
  return <Data of="business">{name}{name && ' '}<span className="cb-host"><Address>{children}</Address></span></Data>
}

// what to look at before sending is a sentence, everything else beside the text is an address or a file
const part = f => ['earlier', 'new_to'].includes(f.key) ? <Data of="business">{f.value}</Data> : <Who name={f.name}>{f.value}</Who>

function RowOf({ label, children }) {
  return <div data-box=""><dt><Data of="business">{label}</Data></dt><dd>{children}</dd></div>
}

export function MailReader({ rt, selection, backend, posts, role, t }) {
  const { close, inputRef } = useContext(RequestContext)
  const { id, draft } = selection
  // a draft is shown as it was written last, whichever answer that was: an older one is gone as soon as the new one is there
  const written = draft && notesOf(Object.values(rt.state.requests)).findLast(w => w.note.draft_id === draft)
  const req = id ? Object.values(rt.state.requests).find(r => r.actions?.some(a => a.action_id === id)) : written?.req
  const action = id && req?.actions.find(a => a.action_id === id)
  const note = written?.note
  const saved = action?.tool === 'save_draft' && action.state === 'done'
  const recorded = selection.record && ['done', 'unsure'].includes(action?.state)
  const current = cardOf(rt.state.requests, draft || action?.draft)
  const available = req && !rt.gone && !rt.head?.marks?.some(m => m.kind === 'erased' && m.turn_id === req.id)
    && ((note && !current) || (isMine(req, rt.me) && (action?.state === 'waiting' || recorded)))
  const awaiting = selection.requested && !action && !rt.gone
  useLayoutEffect(() => {
    // The draft POST and the stream are independent. Keep the selected id
    // briefly if the response arrived first. Only the stream supplies text.
    if (awaiting) {
      const timer = setTimeout(close, 5000)
      return () => clearTimeout(timer)
    }
    if (!available) {
      close()
      inputRef.current?.focus({ preventScroll: true })
    }
  }, [available, awaiting, close, inputRef])
  if (!available) return null
  return <ClientScope id={id ? 'card:' + id : writingOf(draft, req.id)} draft={draft || action?.draft} backend={backend}><Reader key={id || writingOf(draft, req.id)} action={action} written={note} saved={saved} posts={posts} t={t} rid={req.id} asked={req.message}
    editable={!rt.readOnly && isMine(req, rt.me) && (!recorded || (saved && current === action))} backend={backend} cid={rt.cid} role={role} /></ClientScope>
}

function Reader({ action, written, saved, editable, rid, asked = '', cid, backend, posts, role, t }) {
  const { close, inputRef, read, putAway } = useContext(RequestContext)
  const { toast } = useKalmex()
  const { open: openPlace } = usePlaces()
  const ref = useRef(null)
  // a written mail is what the server holds now, the person's own changes too; `note`: as it stood when this window was opened
  const [now, setNow] = useStored(written?.draft_id, rid, cid, backend, !!written)
  const [own, setText] = useState(() => (written && keptDraft(written.draft_id)?.text) ?? null)
  const [opened, setOpened] = useState(now)
  if (!opened && now && own === null) setOpened(now)
  const note = written && opened ? { ...written, ...opened, files: written.files, new_to: opened.to === [written.to].flat().join(', ') ? written.new_to : '' } : written
  const [lacksBox, setLacksBox] = useState(false)          // no Gmail to send it from: the one thing to do is to connect it
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const settled = useRef(false)          // it was given on, or decided: nothing of this window is kept behind it
  const kept = useRef('')
  const draft = action?.draft || note?.draft_id
  const fields = action?.fields || ['to', 'new_to', 'from', 'subject', 'text', 'files'].filter(key => note[key]?.length)
    .map(key => ({ key, label: key === 'files' ? t('hud.chat2.many.files') : t(`hud.flow.key.${key}`), value: Array.isArray(note[key]) ? note[key].join(', ') : note[key] }))
  const get = key => fields.find(f => f.key === key)?.value
  const original = get('text')
  const { client, setClient } = useClient()
  const words = own ?? original                              // with its open places in it; `text` is what stands on the screen
  const text = filled(words, client)
  const changed = text !== original
  const waiting = action?.state === 'waiting'
  const disabled = busy || (waiting && posts.pending(action))
  const letter = letterOf(fields, action?.outside)
  // a draft for nobody yet, or one that leaves the name open: the person chooses, and both stand in it
  const left = placesOf(letter.subject, words).map(p => p.key)              // a place the person wrote over is no place any more
  const places = placesOf(letter.subject, original).filter(p => left.includes(p.key))
  const given = places.filter(p => client?.places?.[p.key] !== undefined)
  const mine = editable && !!draft
  const open = { to: mine && oneReceiver(letter), name: mine && (hasSpot(original) || hasSpot(letter.subject)) }
  useSuggestion({ to: letter.to, from: get('from'), words: asked + '\n' + String(original).trim().split('\n')[0], unsure: !!get('new_to'), wanted: mine && open.to && (!letter.to || open.name || !!get('new_to')) })
  const to = open.to ? client?.email ?? letter.to : letter.to
  // a card that waits keeps its own sender, and a change of it is a change of the card; on a draft it goes along with the press
  const boxes = useEverybody('', editable && !waiting)?.mailboxes || []
  const senders = waiting ? fields.find(f => f.key === 'from')?.choices || [] : boxes
  const from = (!waiting && client?.from) || get('from') || senders[0] || ''
  const pick = (next, before) => { if (own !== null && before?.name && next.name) setText(own.split(before.name).join(next.name)) }
  const subject = filled(letter.subject, client)
  const unnamed = hasSpot(text) || hasSpot(subject) || given.length < places.length          // nobody gets a mail that still says [Client name] or [amount]
  const altered = changed || to !== letter.to || subject !== letter.subject || (!waiting && !!get('from') && from !== get('from'))          // the card's own yes is only for the card's own mail
  const title = subject || action?.title || t('hud.chat2.requests.letter')
  useLayoutEffect(() => { if (document.activeElement !== inputRef.current) ref.current?.focus({ preventScroll: true }) }, [inputRef])          // it can open by itself while the next message is typed
  const dismiss = () => {
    close()
    const trigger = action && document.querySelector(`[data-action-id="${CSS.escape(action.action_id)}"] [data-cb-open]`)
    ;(trigger || inputRef.current)?.focus({ preventScroll: true })
  }
  // Asking prepares a card only. Never approve an edit or a different
  // operation until its own version has arrived and been reviewed.
  const ask = async (what, quiet = false) => {
    settled.current = true
    setBusy(true)
    setProblem(null)
    try {
      const response = await backend.request(`/brain/v2/chats/${encodeURIComponent(cid)}/drafts/${encodeURIComponent(draft)}/ask`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_id: rid, do: what, ...(changed || given.length ? { text } : {}), ...(to !== letter.to ? { to } : {}), ...(from && from !== get('from') ? { sender: from } : {}), ...(subject !== letter.subject ? { subject } : {}),
          ...(given.some(p => client.places[p.key]) ? { filled: Object.fromEntries(given.map(p => [p.place, client.places[p.key]])) } : {}) }),
      })
      const result = await response.json().catch(() => null)
      if (!response.ok) {
        settled.current = false
        setProblem(result?.message || t('hud.chat2.many.blocked'))
        setLacksBox(result?.code === 'no_mailbox' && (!role || role === 'owner'))          // only the owner's mail can be connected
      }
      else if (result?.result) setProblem(result.result)          // no card was made: it went out before, and this says so
      else if (ref.current) {
        if (result?.action_id) read({ id: result.action_id, requested: true })
        else close()
        if (!quiet) toast(t('hud.chat2.requests.ready'))
      }
    } catch { settled.current = false; setProblem(t('hud.chat2.many.blocked')) }
    finally { setBusy(false) }
  }
  const decide = decision => { settled.current = true; return posts.post(action, 'decide', { decision }) }
  // What is typed here is the draft. When the person leaves the window it is kept as it stands; a card that waits is asked for anew with it. Somebody only suggested is nobody they chose.
  const leave = () => {
    const guess = !!client?.suggested
    if (settled.current || busy || !mine || !altered || (guess && own === null && !given.length && from === get('from'))) return
    if (waiting) { if (to && !unnamed) ask(action.tool.replace('_draft', ''), true); return }
    if (!note) return
    const mail = { subject: guess ? filled(letter.subject, { ...client, name: '' }) : subject, text: guess ? filled(words, { ...client, name: '' }) : text, to: guess ? letter.to : to, from }
    if (!mail.text.trim() || kept.current === JSON.stringify(mail)) return
    kept.current = JSON.stringify(mail)
    backend.request(`/brain/v2/chats/${encodeURIComponent(cid)}/drafts/${encodeURIComponent(draft)}/ask`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, keepalive: true,
      body: JSON.stringify({ request_id: rid, do: 'keep', text: mail.text, ...(mail.to && mail.to !== get('to') ? { to: mail.to } : {}), ...(mail.subject !== letter.subject ? { subject: mail.subject } : {}),
        ...(from && from !== get('from') ? { sender: from } : {}) }) })
      .then(response => { if (response.ok) setNow({ ...mail, to: mail.to || letter.to }); else kept.current = '' }).catch(() => { kept.current = '' })
  }
  const leaving = useRef(null)
  leaving.current = leave
  useEffect(() => () => leaving.current(), [])
  const press = what => {
    const matching = waiting && action.tool === what + '_draft'
    if (!matching && (!draft || (saved && !altered && what === 'save'))) return null
    return <Button compact variant={matching || (!waiting && what === 'send') ? 'main' : 'ghost'}
      data-first={matching || undefined} data-testid={'chat2-draft-' + what} disabled={disabled || !text.trim() || !to || (unnamed && what === 'send')}
      onClick={() => matching && !altered ? decide('approve') : ask(what)}>
      {t(matching && altered ? 'hud.chat2.requests.review' : what === 'send' ? 'hud.chat2.many.send' : 'hud.chat2.many.save')}
    </Button>
  }
  const send = box => waiting ? posts.post(action, 'change', { key: 'from', value: box }) : setClient(now => ({ ...now, from: box }))
  const row = f => <div key={f.key}><dt><Data of="business">{f.label}</Data></dt><dd>{part(f)}</dd></div>
  const connect = () => { keepDraft(cid, draft, { client, text: own }); pressedInChat(cid); setLacksBox(false); setProblem(null); openPlace('connections') }
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); toast(t('hud.chat2.draftCopied')) } catch { setProblem(t('hud.chat2.copyFailed')) }
  }
  return <section ref={ref} tabIndex={-1} className="cb cb-mail" aria-label={title} data-testid="chat2-mail"
    onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget) && !e.relatedTarget?.closest?.('[data-k-pop]')) leave() }}
    onKeyDown={e => { if (e.key === 'Escape' && !e.defaultPrevented && !document.querySelector('[data-k-pop]')) {
      e.preventDefault()
      e.stopPropagation()
      dismiss()
    } }}>
    <header><h2><Data of="business">{title}</Data></h2><IconButton icon="close" label={t('hud.chat2.requests.close')} onClick={dismiss} /></header>
    <dl>
      {from && (editable && senders.length > 1 ? <RowOf label={t('hud.flow.key.from')}><SenderBox value={from} choices={senders} disabled={disabled} onPick={send} /></RowOf>
        : row({ key: 'from', label: t('hud.flow.key.from'), value: from }))}
      {open.to ? <RowOf label={t('hud.flow.key.to')}><ClientBox address now={letter.to} onName={pick} /></RowOf> : letter.rows.filter(f => f.key === 'to').map(row)}
      {letter.rows.filter(f => !['from', 'to'].includes(f.key) && !(f.key === 'new_to' && to !== letter.to)).map(row)}
      {open.name && <RowOf label={t('hud.flow.key.name')}><ClientBox now={letter.to} onName={pick} /></RowOf>}
      {mine && places.map(p => <RowOf key={p.key} label={placeLabel(p)}><PlaceBox place={p} hebrew={/[\u0590-\u05ff]/.test(original)} /></RowOf>)}
    </dl>
    {letter.outside.map((source, i) => <Hint key={i} data-wrap>{t('hud.chat2.requests.source', { source })}</Hint>)}
    <Field multiline rows={7} label={t('hud.chat2.many.edit')} value={text} readOnly={!draft || !editable || busy} maxLength={100000}
      onChange={e => setText(edited(words, client, e.target.value))} />
    <footer>
      {editable && <>{lacksBox ? <Button compact variant="main" data-testid="chat2-draft-connect" onClick={connect}>{t('ws.conn.connectService', { service: 'Gmail' })}</Button>
        : <>{press('send')}{press('save')}</>}
        {waiting && <Button compact variant="ghost" disabled={disabled} onClick={() => { putAway(draft); decide('reject') }}>{t('hud.chat2.requests.away')}</Button>}
      </>}
      {mine && opened?.before && text !== opened.before && <IconButton icon="undo" data-testid="chat2-draft-before" label={t('hud.chat2.requests.before')} title={t('hud.chat2.requests.before')} onClick={() => setText(opened.before)} />}
      <IconButton icon="copy" data-testid="chat2-draft-copy" label={t('hud.chat2.draftCopy')} onClick={copy} />
      <ShareButton viewer testid="chat2-draft-share" doc={{ title: letter.subject, text }} backend={backend} />
    </footer>
    {(problem || (action && posts.error(action))) && <Hint data-wrap role="alert"><Data of="business">{problem || t('hud.chat2.many.error')}</Data></Hint>}
  </section>
}
