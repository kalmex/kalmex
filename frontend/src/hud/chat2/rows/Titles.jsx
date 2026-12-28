// Titles of the chat drawn as data (moved from the scaffold ChatColumn.jsx, unchanged): a title is never a parameter
// of t, it is its own isolate inside its slot, closed by titleClosers, so no character of it can move the words after
// it (CONTRACT 18.95, fix round 3 L1). Described: buttons with fixed words, each with what it is about beside it, one
// row of the kit's table per item (fix round 3 M1, round 4 L1 and L2).
import { Fragment } from 'react'
import { Data, Hint, Table, TableRow } from '@kalmex/ui/react'
import { itemNoteParts, titleClosers } from '../requestState.js'

export function TitleSlot({ title, quoted = false, t }) {
  return (
    <bdi data-testid="chat2-title-slot">
      {quoted ? t('hud.chat2.item.open') : null}<Data data-testid="chat2-title" of="model">{title}{titleClosers(title)}</Data>{quoted ? t('hud.chat2.item.close') : null}
    </bdi>
  )
}

export function Described({ testid, rows, t }) {
  return (
    <Table cols="auto minmax(0, 1fr)" data-testid={`${testid}-rows`}>
      {rows.map(({ key, title, button }) => (
        <TableRow key={key}>
          {button(String(title ?? ''))}
          <Hint data-wrap data-testid={testid} dir="auto"><TitleSlot title={title} quoted t={t} /></Hint>
        </TableRow>
      ))}
    </Table>
  )
}

/** The words beside an item's button: its title in quotes (marked when read from outside) and when it was asked. */
export function noteText(note, t, formats) {
  return itemNoteParts(note, formats).map((part, i) => ('title' in part
    ? <TitleSlot key={i} title={part.title} quoted={part.quoted} t={t} /> : <Fragment key={i}>{t(part.key, part.values)}</Fragment>))
}
