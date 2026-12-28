// The refusal display parts: the only places a refusal reaches the screen, and they draw only a refusal value made by
// the shared selection (shell/backend/refusal.js). A plain string, a key or a server's words given to them is not
// drawn.
import { Chip, Cluster, Hint, List, Note, Stack, Text } from '../../lib/kit.js'
import { isRefusal } from '../backend/refusal.js'

const drawn = (value) => isRefusal(value)

/** Problems with a form, read out as soon as they appear (give it a new key per try to read them again). */
export function Problems({ items, id }) {
  const list = (items || []).filter(drawn)
  if (!list.length) return null
  return (
    <div role="alert" id={id} data-problems="">
      <List no>{list.map((p) => <li key={p.key} data-refusal={p.key}>{p.text}</li>)}</List>
    </div>
  )
}

const LOOKS = { note: Note, text: Text, hint: Hint }

/** One refusal, read out at once, with the actions that go with it (`children`, beside the line). look: note, text,
 *  hint, chip (the failed chip with its actions) or inline (one short line in a row). box: div, stack or cluster (the
 *  kit's part around it); `before` is drawn first (a mark). */
export function Refusal({ value, look = 'note', box = 'div', before = null, children = null, ...rest }) {
  if (!drawn(value)) return null
  if (look === 'inline') return <span role="alert" data-refusal={value.key} {...rest}>{value.text}</span>
  if (look === 'chip') {
    return (
      <div role="alert" data-refusal={value.key} {...rest}>
        <Cluster><Chip state="failed">{value.text}</Chip>{children}</Cluster>
      </div>
    )
  }
  const Line = LOOKS[look] || Note
  const Box = box === 'stack' ? Stack : box === 'cluster' ? Cluster : 'div'
  return <Box role="alert" data-refusal={value.key} {...rest}>{before}<Line>{value.text}</Line>{children}</Box>
}

/** A refusal's words inside another part's own line (a page's lead, a menu item), without the alert. */
export function RefusalText({ value }) {
  return drawn(value) ? <span data-refusal={value.key}>{value.text}</span> : null
}

/** A refusal said by the kit's toast. */
export function toastRefusal(toast, value, ...rest) {
  if (drawn(value)) toast(value.text, ...rest)
}
