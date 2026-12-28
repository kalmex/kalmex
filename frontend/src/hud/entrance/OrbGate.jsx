// The log-in page built around the orb. The Kalmex orb is the page: its gold rim and glow are
// the edge of one dark glass disc, and the form lives inside it. The orb answers the person: a field in focus
// wakes its cyan orbit, every keystroke sends a ripple out of the rim, a refused log-in flares the rim, and
// while the log-in runs the thinking orbit turns. On success the form folds into the orb and the orb shrinks
// to the size and place it has in the main view, where the entrance sequence takes over.
//
// Every sign-in screen uses this page (AuthScreen in shell/ui/pieces.jsx); without onSubmit the rows are no form.
//
// Only the look lives here (HUD colors are kit settings, --k-hud-*); the form's words, fields and buttons are
// the kit's parts, passed in by the log-in screen (shell/screens/Login.jsx). The one line of its own says who holds the
// rights, at the bottom of the page.
//
//   <OrbGate label title lead aside language onSubmit formRef describedBy busy error folding onFolded>
//     ...the form's rows
//   </OrbGate>
import './orb-gate.css'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Page, Section, Lead, Stack } from '@kalmex/ui/react'
import { c } from '../tokens.js'
import { prefersReducedMotion } from './entrance.js'
import { bridgeOrb } from './orbBridge.js'
import { PHONE } from '../../shell/phone.js'

// the main view's ring (hud/orb/KalmexOrb.jsx, orbDiameter of the shipped design): the fold ends exactly on it
const MAIN_RING = 310
const FOLD_MS = 900
const BRIDGE_LEAD = 240     // ms before the fold ends that the bridge starts to fade in
const PHONE_RING = 248

// the disc grows with its content (a problem list, a sent-link note): the circle that holds the content box
function discFor(w, h) {
  return Math.max(560, Math.ceil(Math.sqrt(w * w + h * h)) + 40)
}

function Rim({ d }) {
  // drawn on a square of the disc's size plus room for the outer traces
  const pad = 64, S = d + pad * 2, cx = S / 2, R = d / 2
  return (
    <svg width={S} height={S} viewBox={`0 0 ${S} ${S}`} fill="none" aria-hidden="true" focusable="false">
      <defs>
        <linearGradient id="orbGateLine" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" style={{ stopColor: c('ring-amber') }} />
          <stop offset="25%" style={{ stopColor: c('ring-cream') }} />
          <stop offset="48%" style={{ stopColor: c('cyan') }} />
          <stop offset="70%" style={{ stopColor: c('ring-honey') }} />
          <stop offset="100%" style={{ stopColor: c('gold') }} />
        </linearGradient>
        <filter id="orbGateHalo" x="-20%" y="-20%" width="140%" height="140%">
          <feGaussianBlur stdDeviation="6" />
        </filter>
      </defs>
      {/* the orb's fine outer traces */}
      {[16, 30, 46].map((o, i) => (
        <circle key={o} cx={cx} cy={cx} r={R + o} strokeWidth={i === 0 ? 0.8 : 0.5}
          strokeDasharray={i === 1 ? '3 9' : undefined} data-orb-trace={i} style={{ stroke: c('gold') }} />
      ))}
      {/* the rim: a halo and a fine line, the colour travelling round it */}
      <circle cx={cx} cy={cx} r={R} strokeWidth="5" stroke="url(#orbGateLine)" filter="url(#orbGateHalo)" data-orb-rim-glow="" />
      <circle cx={cx} cy={cx} r={R} strokeWidth="1.6" stroke="url(#orbGateLine)" data-orb-rim="" />
    </svg>
  )
}

function Orbits({ d }) {
  const pad = 64, S = d + pad * 2, cx = S / 2, R = d / 2
  return (
    <svg width={S} height={S} viewBox={`0 0 ${S} ${S}`} fill="none" aria-hidden="true" focusable="false">
      {/* the cyan orbit: wakes when a field is in focus */}
      <circle cx={cx} cy={cx} r={R - 10} strokeWidth="1.4" strokeDasharray={`${Math.round(R * 0.9)} ${Math.round(R * 5.4)}`}
        strokeLinecap="round" data-orb-orbit="" style={{ stroke: c('cyan') }} />
      {/* the thinking orbit: turns while the log-in runs */}
      <circle cx={cx} cy={cx} r={R + 22} strokeWidth="1" strokeDasharray="8 14" data-orb-think="" style={{ stroke: c('gold') }} />
    </svg>
  )
}

export default function OrbGate({ label, title, lead, aside, language, onSubmit, formRef, describedBy,
  busy = false, error = 0, folding = false, onFolded, children }) {
  const { t } = useTranslation()
  const disc = useRef(null)
  const content = useRef(null)
  const [d, setD] = useState(620)
  const [focus, setFocus] = useState(false)
  const [pulse, setPulse] = useState(0)
  const [flare, setFlare] = useState(false)
  const [fold, setFold] = useState(null)        // { x, y, s } once the fold has begun

  // the disc holds its content: measured, and measured again when the content changes height
  useLayoutEffect(() => {
    const el = content.current
    if (!el || typeof ResizeObserver === 'undefined') return undefined
    // a phone: the orb crowns the form at a fixed size instead of holding it (orb-gate.css)
    const phone = window.matchMedia ? window.matchMedia(PHONE) : null
    const fit = () => setD(phone && phone.matches ? PHONE_RING : discFor(el.offsetWidth, el.offsetHeight))
    fit()
    const ro = new ResizeObserver(fit)
    ro.observe(el)
    if (phone) phone.addEventListener('change', fit)
    return () => { ro.disconnect(); if (phone) phone.removeEventListener('change', fit) }
  }, [])

  // a refused log-in flares the rim once
  useEffect(() => {
    if (!error) return undefined
    setFlare(true)
    const id = setTimeout(() => setFlare(false), 900)
    return () => clearTimeout(id)
  }, [error])

  // the fold: the form sinks into the orb and the orb travels to the centre at the main view's size
  useEffect(() => {
    if (!folding) return undefined
    const el = disc.current
    if (!el || prefersReducedMotion()) { onFolded && onFolded(); return undefined }
    const r = el.getBoundingClientRect()
    const x = window.innerWidth / 2 - (r.left + r.width / 2)
    const y = window.innerHeight / 2 - (r.top + r.height / 2)
    setFold({ x, y, s: Math.min(1, MAIN_RING / Math.max(1, r.width)) })
    // the hand-over: the bridge fades in over the last of the fold with the ring on the very spot the fold ends
    const phone = window.matchMedia && window.matchMedia(PHONE).matches
    const bridge = phone ? 0 : setTimeout(() => bridgeOrb(MAIN_RING), FOLD_MS - BRIDGE_LEAD)
    const id = setTimeout(() => onFolded && onFolded(), FOLD_MS)
    return () => { clearTimeout(bridge); clearTimeout(id) }
  }, [folding]) // eslint-disable-line react-hooks/exhaustive-deps

  const state = fold ? 'fold' : flare ? 'error' : busy ? 'busy' : focus ? 'focus' : 'idle'
  const discStyle = { '--orb-d': `${d}px` }
  if (fold) Object.assign(discStyle, { '--orb-fold-x': `${fold.x}px`, '--orb-fold-y': `${fold.y}px`, '--orb-fold-s': fold.s })

  return (
    <Page screen data-orb-gate="" data-orb-state={state}>
      <div data-orb-stage="">
        <div data-orb-disc="" ref={disc} style={discStyle}>
          <div data-orb-halo="" aria-hidden="true" />
          <div data-orb-glass="" aria-hidden="true" />
          <div data-orb-spin="" aria-hidden="true"><Rim d={d} /></div>
          <div data-orb-orbits="" aria-hidden="true"><Orbits d={d} /></div>
          {pulse ? <span key={pulse} data-orb-pulse="" aria-hidden="true" /> : null}
          <div data-orb-content="" ref={content}>
            <Section label={label} title={title}>
              {lead ? <Lead>{lead}</Lead> : null}
              {onSubmit ? (
                <form ref={formRef} onSubmit={onSubmit} noValidate aria-describedby={describedBy}
                  onFocus={() => setFocus(true)} onBlur={() => setFocus(false)} onInput={() => setPulse((n) => n + 1)}>
                  <Stack>{children}</Stack>
                </form>
              ) : <Stack>{children}</Stack>}
              {aside}
            </Section>
          </div>
        </div>
        {language ? <div data-orb-language="">{language}</div> : null}
      </div>
      <small data-orb-legal="">{t('auth.legal')}</small>
    </Page>
  )
}
