// Table and list bodies for the conversation transcript.
import { Fragment, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, KeyValue, List, Stack, Table, TableRow, inlineMarkdown, listFromRight } from '../../../lib/kit.js'
import '../chat.css'

const BULLET = /^\s*(?:[-*•]|\d+[.)])\s+/

// the kit's phone width (kit.css: a table stacks and a label sits above its value below 720 px)
const PHONE = '(max-width: 719px)'
const onPhoneWidth = (fn) => {
  if (typeof window === 'undefined' || !window.matchMedia) return () => {}
  const m = window.matchMedia(PHONE)
  m.addEventListener('change', fn)
  return () => m.removeEventListener('change', fn)
}
const phoneNow = () => typeof window !== 'undefined' && !!window.matchMedia && window.matchMedia(PHONE).matches
// a table of up to this many columns keeps its column names on a phone as a table; a wider one is drawn per row
export const TABLE_PHONE_COLUMNS = 3

/** A table in a reply: every value shows what it is, on the phone too. Up to three columns it stays a table with its
 *  column names (never the kit's stacked rows, which drop them); a wider table on a phone is drawn row by row, each
 *  value beside its column's name. Values wrap between words and are never cut (the kit's table of figures: a table
 *  wider than its room scrolls sideways). `TableBody` is the table alone (the new chat draws
 *  it inside its exchange window). */
export function TableBody({ card }) {
  const { t } = useTranslation()
  const phone = useSyncExternalStore(onPhoneWidth, phoneNow, () => false)
  const head = card.head.map((h, i) => <Data key={i} of="model">{inlineMarkdown(h)}</Data>)
  const perRow = phone && card.head.length > TABLE_PHONE_COLUMNS
  return perRow ? (
    <Stack data-table-rows="labelled">{card.rows.map((r, i) => (
      <Stack key={i}>{r.map((cell, k) => <KeyValue key={k} label={head[k] || ''}><Data of="model">{inlineMarkdown(cell)}</Data></KeyValue>)}</Stack>
    ))}</Stack>
  ) : (
    <Table label={t('chat.card.table')} stack={false} figures head={head}>
      {card.rows.map((r, i) => <TableRow key={i}>{r.map((cell, k) => <Data key={k} of="model" data-wrap>{inlineMarkdown(cell)}</Data>)}</TableRow>)}
    </Table>
  )
}

/** A list in a reply (three items or more, each with its detail lines). */
export function ListBody({ card, dir }) {
  return (
    <Data of="model" block part="k-list-words" {...(listFromRight(card.items.map(item => String(item).replace(BULLET, ''))) ? { dir: 'rtl' } : dir ? { dir } : {})}><List ordered={card.ordered} start={card.start}>{card.items.map((item, i) => (
      <li key={i}>{
        String(item).replace(BULLET, '').split('\n').map((line, index) => (
          <Fragment key={index}>{index ? <br /> : null}{inlineMarkdown(line)}</Fragment>
        ))
      }</li>
    ))}</List></Data>
  )
}
