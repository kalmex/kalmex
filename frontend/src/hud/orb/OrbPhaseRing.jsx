import { useId } from 'react'
import { newPhase } from './orbVisual.js'

export { newPhase }
// The mock's ring radius in pixels: every size of the new ring is the mock's pixels times ringUnit(R).
export const ringUnit = radius => radius / 121

// The ring of reading, writing, needs you and done (chat-orb mock). It is always mounted, so a change of state
// eases (orb-phase.css); in standby it is hidden and today's ring shows instead.
export function OrbPhaseRing({ phase, ticks, lit, radius }) {
  const id = useId().replace(/:/g, '')
  const u = ringUnit(radius)
  return <g className="k-orb-phase" data-phase={phase} data-new={newPhase(phase) || undefined}>
    <defs>
      <linearGradient id={`${id}g`} x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" className="k-orb-ring-a" /><stop offset=".45" className="k-orb-ring-b" /><stop offset="1" className="k-orb-ring-c" />
      </linearGradient>
      <filter id={`${id}f`} x="-50%" y="-50%" width="200%" height="200%">
        <feGaussianBlur stdDeviation={4 * u} result="blur" /><feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
      </filter>
    </defs>
    <circle cx="450" cy="260" r={radius + 16 * u} className="k-orb-halo" />
    <circle cx="450" cy="260" r={radius + 34 * u} className="k-orb-halo-outer" />
    <circle cx="450" cy="260" r={radius} className="k-orb-base" stroke={`url(#${id}g)`} filter={`url(#${id}f)`} />
    <g transform="translate(450 260)"><g className={phase === 'reading' ? 'k-orb-reading' : undefined}>
      <circle data-phase-arc r={radius} pathLength="1" transform="rotate(-90)" className="k-orb-arc" filter={`url(#${id}f)`} />
    </g></g>
    {Array.from({ length: ticks }, (_, i) => {
      const angle = -Math.PI / 2 + (i - (ticks - 1) / 2) * .22
      return <circle key={i} cx={450 + Math.cos(angle) * radius} cy={260 + Math.sin(angle) * radius}
        className="k-orb-tick" data-lit={i < lit} filter={i < lit ? `url(#${id}f)` : undefined} />
    })}
  </g>
}
