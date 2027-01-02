// The status line: a small pulsing dot and dim italic words, with its controls at its end. Used for what an answer is
// reading or doing, the delivery lines ("Waiting for the reply" of a resumed request) and Reconnecting; without the pulse
// for the open items and an old chat.
// The dot is the kit's Dot (a state mark the kit declares, so the window's browser
// test knows it is no frame), drawn inline at the start of the words: when the words wrap on a phone, the dot stays
// beside the first word, never alone on a line of its own; only the end slot may move to the next line.
import { c } from '../../tokens.js'
import { Dot } from '../../../lib/kit.js'

export function StatusLine({ pulse = true, children, end = null, role, ...rest }) {
  return (
    <div {...rest} role={role} data-hud="status-line" style={{ display: 'flex', alignItems: 'center', columnGap: 7, padding: '2px 0', flexWrap: 'wrap', fontSize: 11.5 }}>
      <span style={{ flex: '1 1 auto', color: c('text-dim'), fontStyle: 'italic', fontFamily: 'var(--font-ui)', minWidth: 0,
        overflowWrap: 'anywhere' }}><Dot tone="cyan" pulse={pulse} dim={!pulse} lead data-hud="pulse-dot" />{children}</span>
      {end}
    </div>
  )
}
