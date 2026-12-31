// The entrance animation stays intact. This opens the real diagnostic kit window after it finishes.
import './entrance.css'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { TIMELINE, HOLD, entranceLetsThrough } from './entrance.js'

/** The hold ends once the view has mounted and its frames run smoothly again (the 3D core and the waves
 *  compile their drawing on their first frames): at least `min` ms, six smooth frames in a row, at most `max`. */
function useSettled(on, onSettled, min = HOLD.min, max = HOLD.max) {
  const cb = useRef(onSettled)
  cb.current = onSettled
  useEffect(() => {
    if (!on) return undefined
    let raf = 0, last = 0, smooth = 0, gone = false
    const t0 = performance.now()
    const tick = (t) => {
      if (gone) return
      smooth = last && t - last < 22 ? smooth + 1 : 0
      last = t
      if ((t - t0 >= min && smooth >= 6) || t - t0 >= max) { gone = true; cb.current && cb.current(); return }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    // a hidden tab gets no frames at all: a timer lets go at `max` too
    const cap = setTimeout(() => { if (!gone) { gone = true; cancelAnimationFrame(raf); cb.current && cb.current() } }, max + 50)
    return () => { gone = true; cancelAnimationFrame(raf); clearTimeout(cap) }
  }, [on, min, max])
}

/**
 * mode: 'hold' (the background only while the view mounts; then onStart) | 'run' (the full sequence) |
 *       'fade' (reduced motion: no overlay, the view fades in by CSS)
 * onBuilt: the view is whole (the build ended or was skipped)
 * onDone: the hold or reduced-motion fade ended
 */
export default function EntranceSequence({ mode = 'run', hint = true, onStart, onBuilt, onDone }) {
  const { t } = useTranslation()
  const run = mode === 'run'
  const hold = mode === 'hold'
  useSettled(hold, onStart)
  const [fading, setFading] = useState(false)         // the build's frame fades as the view becomes whole
  const built = useRef(false)
  const done = useRef(false)
  const build = useRef(() => {})
  build.current = () => {
    if (built.current) return
    built.current = true
    if (onBuilt) onBuilt()
  }
  const finish = useRef(() => {})
  finish.current = () => { if (!done.current) { built.current = true; done.current = true; onDone && onDone() } }

  // The frame fades as the view becomes whole.
  useEffect(() => {
    if (hold) return undefined
    if (!run) {
      const id = setTimeout(() => finish.current(), 420)
      return () => clearTimeout(id)
    }
    const ids = []
    ids.push(setTimeout(() => setFading(true), (TIMELINE.end - 0.6) * 1000))
    ids.push(setTimeout(() => build.current(), TIMELINE.end * 1000))
    return () => ids.forEach(clearTimeout)
  }, [run, hold]) // eslint-disable-line react-hooks/exhaustive-deps

  // Keep the browser's original activation. A synthetic click would fire twice on touch.
  useEffect(() => {
    if (!run && !hold) return undefined
    const skip = (e) => {
      if (done.current) return
      if (e.type === 'keydown' && ['Shift', 'Control', 'Alt', 'Meta'].includes(e.key)) return
      const aimed = e.target
      const deliver = entranceLetsThrough({ type: e.type, key: e.key,
        control: !!aimed?.closest?.('button, a[href], input, textarea, select, [role="button"], [role="tab"], [contenteditable="true"]'),
        // the chat's own parts: its panel and its typing box, which sits beside the panel, not inside it
        inPanel: !!aimed?.closest?.('[data-hud="chat-panel"], [data-hud="composer"]'),
        onPage: !aimed || aimed === document || aimed === document.documentElement || aimed === document.body,
        panelOpen: !!document.querySelector('[data-hud="chat-panel"]') })
      if (!deliver) { e.preventDefault(); e.stopPropagation() }
      if (hold) finish.current()
      else { setFading(true); build.current() }
    }
    window.addEventListener('keydown', skip, true)
    window.addEventListener('pointerdown', skip, true)
    return () => {
      window.removeEventListener('keydown', skip, true)
      window.removeEventListener('pointerdown', skip, true)
    }
  }, [run, hold])

  if (!run) return null

  return (
    <div data-entrance-overlay="" data-fading={fading ? '' : undefined}
      role="status" aria-label={t('entrance.title')}>
      {/* the ignition: two rings thrown off the orb as it lights */}
      <div data-entrance-ignite="" aria-hidden="true"><i /><i /><i /></div>
      {/* the frame: four corners and two hairlines drawn in from the middle */}
      <div data-entrance-frame="" aria-hidden="true">
        <i data-c="ts" /><i data-c="tl" /><i data-c="bs" /><i data-c="bl" /><i data-c="te" /><i data-c="tr" /><i data-c="be" /><i data-c="br" />
        <b data-h="top" /><b data-h="bottom" />
      </div>
      {hint && !fading ? <p data-entrance-hint="">{t('entrance.skip')}</p> : null}
    </div>
  )
}
