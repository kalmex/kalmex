// The entrance sequence: after a log-in the main view starts as its background only, then builds
// itself in around the orb, with a short system check beside it. This file is the plain logic (no React, no
// DOM needed), so node can test it: when it plays, its timeline, and what each check line may say.
//
//   armEntrance()          a log-in succeeded: the next main view plays the entrance (once)
//   entranceArmed()        the main view asks whether to play it
//   finishEntrance()       played or skipped: it will not play again until the next log-in
//   holdGuestRedirect()    the log-in screen keeps itself on screen while its form folds into the orb
//   TIMELINE, PARTS        when each part of the main view arrives (seconds)
//   entranceLetsThrough()  which press still reaches the chat during the entrance

const KEY = 'kalmex.entrance'
const PENDING_CHECK = 'kalmex.entrance.system-check'
const CHECK_DUE = 'kalmex.entrance.system-check-due'

function store() {
  try { return globalThis.sessionStorage || null } catch { return null }
}

/** A log-in succeeded: the next main view in this tab plays the entrance. */
export function armEntrance(s = store()) {
  saveEntranceCheck(null, s)
  try { s && (s.setItem(KEY, String(Date.now())), s.setItem(CHECK_DUE, '1')) } catch { /* blocked storage: no entrance, the app still opens */ }
}

/** True when a log-in in this tab has not yet had its entrance (stale after ten minutes). */
export function entranceArmed(s = store(), now = Date.now()) {
  let at = 0
  try { at = Number((s && s.getItem(KEY)) || 0) } catch { at = 0 }
  return at > 0 && now - at < 10 * 60 * 1000
}

/** The entrance played (or was skipped): not again until the next log-in. */
export function finishEntrance(s = store()) {
  try { s && s.removeItem(KEY) } catch { /* blocked storage */ }
}

// Keep the recorded result in this tab across reloads, scoped to its person and business.
export function readEntranceCheck(s = store()) {
  try { return JSON.parse(s?.getItem(PENDING_CHECK) ?? 'null') } catch { return null }
}

export function saveEntranceCheck(check, s = store()) {
  try {
    if (check) s?.setItem(PENDING_CHECK, JSON.stringify(check))
    else s?.removeItem(PENDING_CHECK)
  } catch { /* blocked storage: the mounted screen can still present the result */ }
}

/** The system check may open by itself once per log-in: true until the person has seen it. */
export function entranceCheckDue(s = store()) {
  try { return s?.getItem(CHECK_DUE) === '1' } catch { return false }
}

/** The person saw the system check: it does not open by itself again until the next log-in. */
export function finishEntranceCheck(s = store()) {
  saveEntranceCheck(null, s)
  try { s?.removeItem(CHECK_DUE) } catch { /* blocked storage */ }
}

// ---------------------------------------------------------------- the fold's hold on the sign-in route

let holding = false
let holdTimer = null
const holders = new Set()
const tell = () => { for (const fn of [...holders]) { try { fn() } catch { /* one listener failing stops none */ } } }

/** While true the sign-in route stays on the log-in screen although the person is signed in, so the form
 *  can fold into the orb first. It always lets go by itself after `maxMs`. */
export function holdGuestRedirect(on, maxMs = 4000) {
  clearTimeout(holdTimer); holdTimer = null
  if (holding === !!on) return
  holding = !!on
  if (holding) holdTimer = setTimeout(() => holdGuestRedirect(false), maxMs)
  tell()
}
export const guestRedirectHeld = () => holding
export function subscribeHold(fn) { holders.add(fn); return () => holders.delete(fn) }

// ---------------------------------------------------------------- the timeline

/** Seconds from the start of the entrance. Background only at 0; each part arrives at its time. */
export const TIMELINE = Object.freeze({
  orb: 0.25,        // the orb ignites: the ring flares, then the particle core is born
  core: 0.7,
  frame: 1.2,       // the HUD frame draws in from the corners
  corners: 1.45,    // the overview lamp and the corner controls
  bars: 2.05,       // the status bar, the bottom controls, the state pill
  windows: 2.65,    // the windows column
  verdict: 3.1,     // the closing line
  end: 4.4,         // the frame fades away; the main view is whole and usable
})
/** The particle core boils as it is born, then calms to its idle motion (seconds from the start of the
 *  entrance): full boil until `peak`, eased down to idle by `calm`. */
export const BOIL = Object.freeze({ peak: 1.6, calm: 4.6 })

/** How hard the core boils at `t` seconds into the entrance: 1 (full) to 0 (idle). */
export function boilAt(t) {
  if (!(t >= 0)) return 0
  if (t <= BOIL.peak) return 1
  if (t >= BOIL.calm) return 0
  const x = (t - BOIL.peak) / (BOIL.calm - BOIL.peak)
  return 1 - x * x * (3 - 2 * x)
}
/** Before the timeline: the background only while the view mounts (ms): at least `min`, at most `max`. */
export const HOLD = Object.freeze({ min: 350, max: 1300 })
export const PARTS = Object.freeze(['orb', 'core', 'frame', 'corners', 'bars', 'windows'])

/** Under prefers-reduced-motion the entrance is one short fade of the whole view. */
export const REDUCED_MS = 360

export const prefersReducedMotion = () =>
  typeof window !== 'undefined' && !!window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches

// An empty area only skips. Controls and the chat receive the original event.
export function entranceLetsThrough({ type, key = '', control = false, inPanel = false, onPage = false, panelOpen = false }) {
  if (control || inPanel) return true
  return type === 'keydown' && key.length === 1 && onPage && panelOpen
}
