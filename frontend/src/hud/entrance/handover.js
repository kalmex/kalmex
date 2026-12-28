// The one hand-over from a screen on the orb page to the main view (ANY-PROVIDER, S10.33): the log-in and the key setup
// both end the same way. The next main view plays its entrance once for this hand-over; its code starts loading while the
// orb folds (a phone has no HUD). The caller then sets its OrbGate `folding` and, on `onFolded`, lets the person through.
import { armEntrance } from './entrance.js'
import { PHONE } from '../../shell/phone.js'

export function beginHandOver() {
  armEntrance()
  try {
    if (!matchMedia(PHONE).matches) import('../HudScreen.jsx').catch(() => {})
  } catch { /* no matchMedia: nothing to preload */ }
}
