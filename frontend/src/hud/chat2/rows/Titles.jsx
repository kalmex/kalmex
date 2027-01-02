// Titles of the chat drawn as data: a title is never a parameter
// of t, it is its own isolate inside its slot, closed by titleClosers, so no character of it can move the words after
// it. Described: buttons with fixed words, each with what it is about beside it, one
// row of the kit's table per item.
import { Data, Hint, Table, TableRow } from '@kalmex/ui/react'
import { titleClosers } from '../requestState.js'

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
