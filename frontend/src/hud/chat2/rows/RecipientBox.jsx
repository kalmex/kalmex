// The approval card's recipient box (S18 - B6-P2-REDESIGN, the design ruling of 24 Nov, item 2): every recipient of
// the action drawn in an isolated left-to-right box byte for byte as it will be sent (recipientUnits.js), with the
// label the backend gave it (services/agent/card_recipients.py: written by the person, written but not plainly, not in
// their words). The person approves what they see; nothing here decides who it goes to.
import { Data, List, Meta } from '../../../lib/kit.js'
import { recipientUnits } from './recipientUnits.js'

/** One recipient value, drawn unit by unit in stored order. */
export function RecipientValue({ value, t }) {
  const units = recipientUnits(value)
  // a row of one flex item per code point: flex items are laid out in their order on the row's own direction, never
  // reordered by the bidi algorithm; the row is isolated from the text around it (layout only, no look of its own)
  const row = { display: 'inline-flex', flexDirection: 'row', direction: 'ltr', unicodeBidi: 'isolate', flexWrap: 'wrap' }
  const unit = { whiteSpace: 'pre', unicodeBidi: 'isolate' }
  return (
    <span dir="ltr" style={row} data-testid="chat2-recipient-value" data-value={value}>
      {units.map((u, i) => (
        <span key={i} style={unit} data-cp={u.cp} data-hidden={u.hidden ? 'true' : undefined}
          aria-label={u.hidden ? t('hud.chat2.recipients.hidden', { code: u.text }) : undefined}>
          {u.hidden ? <Meta><Data of="person">{u.text}</Data></Meta> : <Data of="person">{u.text}</Data>}</span>
      ))}
    </span>
  )
}

/** The recipient list of an approval card: `recipients` [{ value, source }] as the approval carries it. */
export function RecipientBox({ recipients, t }) {
  const list = Array.isArray(recipients) ? recipients.filter(r => r && typeof r.value === 'string') : []
  if (!list.length) return null
  return (
    <div role="group" data-testid="chat2-approval-recipients" aria-label={t('hud.chat2.recipients.label')}>
      <List>
        {list.map((r, i) => (
          <li key={i} data-testid="chat2-recipient" data-source={r.source || 'not_in_words'}>
            <RecipientValue value={r.value} t={t} />
            {' '}<Meta>{t(`hud.chat2.recipients.source.${r.source || 'not_in_words'}`)}</Meta>
          </li>
        ))}
      </List>
    </div>
  )
}
