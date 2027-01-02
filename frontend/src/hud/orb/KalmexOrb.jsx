// The gold ring of the Kalmex orb: the ring, its fine outer rings, the quiet waves around it, the thinking orbit and the
// inner swirl. Its colors are kit settings (--k-hud-*).
import { OrbPhaseRing, newPhase, ringUnit } from './OrbPhaseRing.jsx'
import { c } from '../tokens.js'

const GOLD = c('gold')
const R = 155                                  // the ring's radius in the drawing (lib/orbScreen.js RING_R)
const OUTER = [23, 39, 57, 75, 95].map(offset => R + offset)

// Rings that swell out of the ring: subtle at rest, bright while it works
function SoundWaves({ cx, cy, active }) {
  const waves = [0, 1, 2, 3]
  return (
    <g>
      {waves.map(i => (
        <circle key={i} cx={cx} cy={cy} r={R}
          strokeWidth={active ? 1.5 : 0.8} fill="none"
          opacity={active ? 0.55 : 0.18}
          className={`sound-wave wave-${i}`}
          style={{ stroke: GOLD, transformOrigin: `${cx}px ${cy}px` }}
        />
      ))}
    </g>
  )
}

export default function KalmexOrb({ state = 'idle', word }) {
  const W = 900, H = 520
  // The ring is dead-centre so it is concentric with the particle ball (both at screen centre).
  const cx = W / 2, cy = H / 2

  const isActive    = state !== 'idle'
  const isThinking  = state === 'thinking'

  return (
    <div className="kalmex-orb-wrap" data-state={state} style={{ width: W, height: H, '--front-orb-radius': `${R}px`, '--k-orb-u': ringUnit(R) }}>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} fill="none" style={{ overflow: 'visible' }} aria-hidden="true">
        <defs>
          <linearGradient id="orbLine" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" style={{ stopColor: c('ring-amber') }}/>
            <stop offset="25%" style={{ stopColor: c('ring-cream') }}/>
            <stop offset="55%" style={{ stopColor: c('ring-honey') }}/>
            <stop offset="82%" style={{ stopColor: c('ring-pale') }}/>
            <stop offset="100%" style={{ stopColor: GOLD }}/>
          </linearGradient>
          <filter id="orbLineHalo" x="-30%" y="-30%" width="160%" height="160%">
            <feGaussianBlur stdDeviation={4}/>
          </filter>
        </defs>

        <g className="k-orb-today" data-hidden={newPhase(state) || undefined}>
        {/* outer thin rings */}
        {OUTER.map((r, i) => (
          <circle key={i} cx={cx} cy={cy} r={r}
            strokeWidth={i === 0 ? 0.8 : 0.4}
            strokeOpacity={0.15 - i * 0.02} fill="none"
            strokeDasharray={i % 2 ? '3 7' : 'none'}
            style={{ stroke: GOLD }}
          />
        ))}

        {/* Sound waves */}
        <SoundWaves cx={cx} cy={cy} active={isActive}/>

        {/* thinking dashed orbit */}
        {isThinking && (
          <circle cx={cx} cy={cy} r={R+22} strokeWidth="1"
            strokeOpacity="0.45" strokeDasharray="8 14" fill="none"
            className="orb-orbit-cw" style={{ stroke: GOLD, transformOrigin:`${cx}px ${cy}px` }}/>
        )}

        {/* A fine line and its halo replace the broad filled rim. */}
        <circle cx={cx} cy={cy} r={R} strokeWidth={3.75}
          strokeOpacity={0.6} fill="none" filter="url(#orbLineHalo)" className="orb-ring-glow" style={{ stroke: GOLD }}/>
        {/* Measure the visible ring itself, not the much larger SVG canvas. */}
        <circle data-orb-ring cx={cx} cy={cy} r={R} stroke="url(#orbLine)" strokeWidth={2.5}
          strokeOpacity="0.98" fill="none" className="orb-ring-bright"/>

        {/* inner swirl - visible in idle too, slower */}
        <circle cx={cx} cy={cy} r={R*0.58} strokeWidth="1.5"
          strokeOpacity={isActive ? 0.45 : 0.15} fill="none" strokeDasharray="55 25"
          className="orb-orbit-cw" style={{ stroke: GOLD, transformOrigin:`${cx}px ${cy}px` }}/>
        <circle cx={cx} cy={cy} r={R*0.35} strokeWidth="1"
          strokeOpacity={isActive ? 0.3 : 0.1} fill="none" strokeDasharray="28 18"
          className="orb-orbit-ccw" style={{ stroke: GOLD, transformOrigin:`${cx}px ${cy}px` }}/>
        </g>
        <OrbPhaseRing phase={state} radius={R} />

      </svg>
      {word && <div className="k-orb-word" aria-live="polite">{word}</div>}
    </div>
  )
}
