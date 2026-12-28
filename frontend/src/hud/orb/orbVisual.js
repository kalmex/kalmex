// The new orb states' particle values (chat-orb mock, CORE) and the light geometry (mock, frame()).
// The ring, the energy and the light's colour per state are CSS (packages/kalmex-ui/src/orb-phase.css, glass.css).
export const PHASES = Object.freeze({
  writing: { radius: 1.05 },
  reading: { radius: 1, speed: 1.7 },
  waiting: { radius: .86, speed: .45 },
  done: { radius: .78, speed: .6 },
})
export const newPhase = phase => ['writing', 'reading', 'waiting', 'done'].includes(phase)
export const beatAt = (seconds, reduced = false) => reduced ? .5 : .5 + .5 * Math.sin(2 * Math.PI * seconds / 2.4)
export function particlePhase(phase, t, reduced, design) {
  const values = PHASES[phase]
  if (!newPhase(phase)) return null
  return { radius: values.radius + (phase === 'waiting' ? beatAt(t, reduced) * .14 : 0),
    speed: phase === 'writing' ? design.particleSpeakingSpeed : values.speed }
}

export function lightGeometry(orb, box, viewport) {
  const dx = orb.x - (box.x + box.width / 2), dy = orb.y - (box.y + box.height / 2)
  const distance = Math.hypot(dx, dy), ux = distance ? dx / distance : 0, uy = distance ? dy / distance : 0
  const near = Math.max(0, 1 - distance / (Math.max(viewport.width, viewport.height) * 1.05))
  const clamp = value => Math.max(0, Math.min(100, value))
  return { angle: Math.atan2(dy, dx) * 180 / Math.PI + 90, near,
    lx: clamp((orb.x - box.x) / Math.max(1, box.width) * 100), ly: clamp((orb.y - box.y) / Math.max(1, box.height) * 100),
    gx: ux * 4, gy: uy * 4, sx: -ux * 10 * (.4 + near), sy: -uy * 10 * (.4 + near) + 4 }
}
