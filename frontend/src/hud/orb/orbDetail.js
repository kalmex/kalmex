// How finely the cloud is drawn follows the time a frame really takes, measured in the cloud's own loop: a machine
// without a graphics card draws the same moving cloud coarser, in every state and under every window. The cloud
// is never stopped to save work.
import { useRef, useState } from 'react'
import { useFrame } from '@react-three/fiber'

// Keep at least one canvas pixel per CSS pixel, including when the orb is docked.
// Save the full-screen glow pass first, then draw fewer particles.
export const DETAIL = Object.freeze([
  { dpr: [1, 1.5], glow: true, share: 1 },
  { dpr: 1, glow: false, share: 1 },
  { dpr: 1, glow: false, share: 0.75 },
])
const WINDOW_S = 2            // the frames of this long are judged together
const SLOW_S = 1 / 24         // an average frame above this: one step coarser
const FAST_S = 1 / 29         // allow some jitter on displays capped at 30 fps
const QUIET = 3               // consecutive fast windows before a retry
const PAUSE_S = 0.5           // a longer gap is a hidden tab or a stall, not the cost of drawing

/** Retry after 6, 12, 24, then at most 48 quiet seconds. A sustained successful retry clears that level's delay. */
export function judge({ level, fast = 0, wait = {} }, seconds) {
  if (seconds > SLOW_S && level < DETAIL.length - 1) {
    const delay = wait[level] ? Math.min(wait[level] * 2, QUIET * 8) : QUIET
    return { level: level + 1, fast: 0, wait: { ...wait, [level]: delay } }
  }
  if (seconds > FAST_S) return { level, fast: 0, wait }
  fast += 1
  if (fast === QUIET && wait[level]) wait = { ...wait, [level]: 0 }
  if (level > 0 && fast >= (wait[level - 1] || QUIET)) return { level: level - 1, fast: 0, wait }
  return { level, fast, wait }
}

/** Sits inside the canvas: times the frames and reports the level to draw at. */
export function FrameTime({ level, onLevel }) {
  const seen = useRef({ time: 0, frames: 0, state: { level } })
  useFrame((_, dt) => {
    const now = seen.current
    if (dt > PAUSE_S) return
    now.time += dt
    now.frames += 1
    if (now.time < WINDOW_S) return
    const next = judge(now.state, now.time / now.frames)
    now.time = 0
    now.frames = 0
    if (next.level !== now.state.level) onLevel(next.level)
    now.state = next
  })
  return null
}

export function useDetail() {
  const [level, setLevel] = useState(0)
  return [DETAIL[level], setLevel, level]
}
