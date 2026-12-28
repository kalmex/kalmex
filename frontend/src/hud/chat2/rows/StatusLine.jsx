// The approved status line (chat screen slice 1, DESIGN Part 3 "The status line"; the look of the old panel's stage
// label): a small pulsing dot and dim italic words, with its controls (Stop) at its end. Used for running work and the
// step it is on, waiting for an approval, a plan, Stopped (no pulse), the delivery lines kept by the Checking ruling
// ("Waiting for the reply" of a resumed request) and Reconnecting.
// S28 - CHAT-EXCHANGE-WINDOW fix 2: the dot is the kit's Dot (a state mark the kit declares, so the window's browser
// test knows it is no frame), drawn inline at the start of the words: when the words wrap on a phone, the dot stays
// beside the first word, never alone on a line of its own; only the end slot (Stop) may move to the next line.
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
