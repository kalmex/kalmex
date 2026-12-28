// Links that arrive by e-mail, read once at start-up, before the router can redirect away from them:
//   <app>/?token_hash=<hash>&type=signup|recovery  a confirmation or reset link sent to the app's root (the
//                                                  default e-mail templates): moved to /confirm or /reset/new
// Replace the root URL so the router opens the confirmation or reset screen.
import { parseAuthLink } from '../../lib/authLinks.js'

const SCREEN_FOR = { signup: '/confirm', invite: '/confirm', magiclink: '/confirm', email: '/confirm', recovery: '/reset/new' }

export function captureEmailLinks(loc = globalThis.location, hist = globalThis.history) {
  if (!loc) return { moved: null }
  const link = parseAuthLink(loc.search)
  const moved = link && SCREEN_FOR[link.type] && !['/confirm', '/reset/new'].includes(loc.pathname) ? SCREEN_FOR[link.type] : null
  if (moved) {
    try { hist.replaceState(hist.state, '', moved + loc.search + loc.hash) } catch { /* not fatal */ }
  }
  return { moved }
}
