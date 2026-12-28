import { useState, useEffect, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, DocumentLink, Hint, Stack, Table, TableRow } from '../../lib/kit.js'
import { createHistoryApi } from '../../lib/historyApi.js'
import { MapCards } from './MapCards.jsx'
import { refusalOf } from '../../shell/backend/refusal.js'
import { Refusal } from '../../shell/ui/refusal.jsx'
import { sourceLabels, sourceName } from '../../../../packages/kalmex-ui/src/js/sourceLinks.js'

// Search results supply titles only. A read record is what earns a link.
function sources(rows) {
  const titles = new Map()
  const pages = new Map()
  for (const row of rows) {
    if (Array.isArray(row.pages)) for (const page of row.pages) titles.set(page?.url, page?.title)
    const url = row.read || (row.kind && row.url)
    if (typeof url !== 'string' || !sourceName(url) || row.used === false) continue
    pages.set(url, { url, title: row.title || pages.get(url)?.title, kind: row.kind })
  }
  const labels = sourceLabels(pages.keys())
  return [...pages.values()].map(({ url, title, kind }) => {
    const name = title || titles.get(url)
    const site = labels.get(url)
    return { url, kind, label: typeof name === 'string' && name && name !== site && !sourceName(name) ? `${name} - ${site}` : site }
  })
}

function Pages({ rows, t }) {
  return <Stack>{rows.map(({ label, url, kind }) =>
    <Table key={url} cols="minmax(0, 1fr) auto" stack={false} label={t(kind ? 'hud.chat2.proof.own' : 'hud.chat2.proof.web')}>
      <TableRow>
        <DocumentLink href={url} data-wrap><Data of="business">{label}</Data></DocumentLink>
        <Hint>{t(`hud.chat2.proof.${kind || 'read'}`)}</Hint>
      </TableRow>
    </Table>
  )}</Stack>
}

function PrivatePages({ load, chat, request, t }) {
  const [items, setItems] = useState(null)
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    load(chat, request, signal).then(data => {
      if (!signal.aborted) setItems(data.sources || [])
    }).catch(() => { if (!signal.aborted) setItems([]) })
    return () => controller.abort()
  }, [load, chat, request])
  if (!items) return <Hint>{t('hud.chat2.loading')}</Hint>
  const own = sources(items.filter(row => row.kind))
  return own.length ? <Pages rows={own} t={t} /> : <Hint>{t('hud.chat2.proof.unavailable')}</Hint>
}

const FIRST = 4

/** What a work that stopped, failed or was cut off had already found: pages, mails, events and files with their links,
 *  read from its saved state when it is shown. `quiet`: say nothing when it had found nothing (under an answer). */
export function FoundSoFar({ backend, chat, request, quiet = false }) {
  const { t } = useTranslation()
  const [items, setItems] = useState(null)
  const [problem, setProblem] = useState(null)
  const [all, setAll] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    Promise.resolve().then(() => createHistoryApi(backend).found(chat, request, signal)).then(data => { if (!signal.aborted) setItems(data?.sources || []) },
      error => { if (!signal.aborted) setProblem(error || new Error()) })
    return () => controller.abort()
  }, [backend, chat, request])
  const rows = items ? sources(items) : []
  const word = !items ? 'hud.chat2.loading' : rows.length ? null : 'hud.chat2.proof.foundNone'
  if (problem && !quiet) return <Refusal value={refusalOf(t, problem, 'ws.ops.loadFailed')} />
  if (word) return quiet ? null : <Hint data-testid="found-none">{t(word)}</Hint>
  const more = rows.length > FIRST && !all
  return <Stack data-testid="found-so-far">
    <Hint data-wrap>{t('hud.chat2.proof.foundSoFar')}</Hint>
    <Pages rows={all ? rows : rows.slice(0, FIRST)} t={t} />
    {more ? <div><Button compact variant="ghost" onClick={() => setAll(true)}>{t('hud.chat2.proof.foundMore', { count: rows.length - FIRST })}</Button></div> : null}
  </Stack>
}

export function SearchProof({ req, result, chat, api, backend }) {
  const load = useMemo(() => api?.sources || (backend && createHistoryApi(backend).sources), [api, backend])
  const [open, setOpen] = useState(false)
  const rows = result?.search_proof
  const { t } = useTranslation()
  const records = (rows || [
    ...(req?.lookups || []).filter(x => x.recorded && !x.refused).flatMap(x => x.asked?.evidence || []),
    ...(req?.answer?.notes || []).flatMap(note => note?.evidence || []),
  ]).filter(Boolean)
  const maps = !result && load && req?.id && chat && records.some(row => row.maps)
    ? <MapCards key={JSON.stringify([chat, req.id])} load={load} chat={chat} request={req.id} /> : null
  const privateRead = load && !result?.shared && (chat || result?.conversation_id) &&
    (req?.id || result?.request_id) && records.some(row => row.private)
  const pages = sources(records)
  if (!privateRead && !pages.length) return maps
  return (
    <>
      {maps}
      <Stack data-testid="search-proof">
        <Button compact variant="ghost" icon={open ? 'up' : 'down'} aria-expanded={open} onClick={() => setOpen(!open)}>
          <Hint>{t('hud.chat2.proof.own')}</Hint>
        </Button>
        {open ? <>
          {pages.length ? <Pages rows={pages} t={t} /> : null}
          {privateRead ? <PrivatePages key={JSON.stringify([chat, req?.id, result?.request_id])} load={load}
            chat={chat || result?.conversation_id} request={req?.id || result?.request_id} t={t} /> : null}
        </> : null}
      </Stack>
    </>
  )
}
