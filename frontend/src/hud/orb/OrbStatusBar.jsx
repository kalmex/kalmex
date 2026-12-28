/**
 * OrbStatusBar - the orb's state cluster (core ball + its ring + STANDBY + 3 dots) in the
 * lower part of the main screen (copied from the current main screen). Colors are kit settings, words
 */
import { c } from '../tokens.js'

const A = c('gold'), B = c('gold-bright')

export default function OrbStatusBar({ state = 'idle', label, mode = null }) {
  const W = 420, H = 154
  const cx = W / 2, cy = 48
  const isActive = state !== 'idle'

  return (
    <div data-hud="status-bar" style={{
      position: 'fixed', left: 0, right: 0, bottom: 26, display: 'flex',
      justifyContent: 'center', zIndex: 18, pointerEvents: 'none',
    }}>
      <svg className="orb-status-bar" width={W} height={H} viewBox={`0 0 ${W} ${H}`} fill="none" style={{ transition: 'filter .8s ease', overflow: 'visible' }}>
        <defs>
          <filter id="sbBlur" x="-60%" y="-60%" width="220%" height="220%">
            <feGaussianBlur stdDeviation="4" result="b" />
            <feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
        </defs>

        {/* extension lines */}
        <line x1={cx - 150} y1={cy} x2={cx - 28} y2={cy} strokeWidth="1" opacity={isActive ? 0.5 : 0.18} strokeDasharray="4 3" style={{ stroke: A }} />
        <line x1={cx + 28} y1={cy} x2={cx + 150} y2={cy} strokeWidth="1" opacity={isActive ? 0.5 : 0.18} strokeDasharray="4 3" style={{ stroke: A }} />

        <line x1={cx - 85} y1={cy} x2={cx + 85} y2={cy} strokeWidth="3" strokeDasharray="0.1 6.1"
          strokeLinecap="round" opacity="0.3" style={{ stroke: A }} />

        {/* center ring + ball */}
        <circle cx={cx} cy={cy} r={20} strokeWidth="1.5" strokeOpacity="0.7" filter="url(#sbBlur)" className="orb-center-ring" style={{ stroke: A, fill: c('core-black') }} />
        <circle cx={cx} cy={cy} r={6} opacity="0.95" className="orb-center" style={{ fill: B, filter: `drop-shadow(0 0 10px ${A})` }} />

        {/* label */}
        <text x={cx} y={cy + 44} textAnchor="middle" fontSize="13" fontFamily="'Share Tech Mono', monospace" letterSpacing="0.4em" opacity="0.75" style={{ fill: A, textTransform: 'uppercase' }} data-hud="state-label">{label}</text>

        {/* the quiet line: the model a new chat's replies run on (GET /models, S10 - MODEL-SELECTOR-M4)*/}
        {mode && (
          <g role="img" aria-label={mode.label} data-hud="orb-mode">
            <text x={cx} y={cy + 62} textAnchor="middle" fontSize="11" fontFamily="'Share Tech Mono', monospace" letterSpacing="0.1em"
              opacity="0.62" style={{ fill: A }} aria-hidden="true">{mode.text}</text>
          </g>
        )}

        {/* three dots */}
        {[0, 1, 2].map(i => (
          <circle key={i} cx={cx + (i - 1) * 12} cy={cy + 80} r={2.5} className={`orb-dot-blink blink-${i}`} style={{ fill: A }} />
        ))}

      </svg>
    </div>
  )
}
