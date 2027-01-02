/**
 * KalmexCore3D - the cyan particle core of the Kalmex orb: dead centre on the main screen, tracking the docked ring in
 * chat. The cloud follows the state of the chat; its color is a kit setting (--k-hud-particles).
 */
import React, { useRef, useMemo, useEffect } from 'react'
import { Canvas, useFrame } from '@react-three/fiber'
import { EffectComposer, Bloom } from '@react-three/postprocessing'
import * as THREE from 'three'
import { hideWhileLost } from '../../lib/glLoss.js'
import { boilAt } from '../entrance/entrance.js'
import { particlePhase, newPhase } from './orbVisual.js'
import { usePhaseRedraw } from './usePhaseRedraw.js'
import { FrameTime, useDetail } from './orbDetail.js'
import { readColor, toHex } from '../tokens.js'

// The DECORATIVE 3D orb must never crash the whole app. After a few minutes the WebGL context can be
// lost (GPU pressure) and the Bloom post-processing then renders against a null context -> an uncaught
// TypeError that blanked the page. This boundary catches any render error from the canvas subtree,
// hides the orb, and retries a remount a few seconds later (context often recovers). Chat/UI survive.
class OrbBoundary extends React.Component {
  constructor(props) { super(props); this.state = { dead: false }; this._tries = 0 }
  static getDerivedStateFromError() { return { dead: true } }
  componentDidCatch(err) {
    try { console.warn('[orb] 3D crashed - hiding orb:', err?.message) } catch {}
    clearTimeout(this._t)
    if (this._tries < 3) {
      this._tries += 1
      this._t = setTimeout(() => this.setState({ dead: false }), 8000)
    }
  }
  componentWillUnmount() { clearTimeout(this._t) }
  render() { return this.state.dead ? null : this.props.children }
}

const N = 1200

function normalizeState(state) {
  const s = String(state || '').toLowerCase()
  if (newPhase(s)) return s
  if (s.includes('think') || s.includes('process')) return 'processing'
  return 'standby'
}

// the soft round point every particle is drawn with (a light mask: only its brightness counts)
function makeSprite() {
  const c = document.createElement('canvas')
  c.width = c.height = 64
  const ctx = c.getContext('2d')
  const g = ctx.createRadialGradient(32, 32, 0, 32, 32, 32)
  const w = readColor('white')
  const at = (alpha) => `rgba(${w.r},${w.g},${w.b},${alpha})`
  g.addColorStop(0, at(1))
  g.addColorStop(0.35, at(0.55))
  g.addColorStop(1, at(0))
  ctx.fillStyle = g
  ctx.fillRect(0, 0, 64, 64)
  return new THREE.CanvasTexture(c)
}

/** The particle color from the kit settings, re-read whenever the settings change. */
function useParticleColor() {
  const color = useMemo(() => new THREE.Color(toHex(readColor('particles'))), [])
  useEffect(() => {
    const reread = () => color.set(toHex(readColor('particles')))
    document.addEventListener('k:prefs', reread)
    return () => document.removeEventListener('k:prefs', reread)
  }, [color])
  return color
}

// boil: the entrance after a log-in has started. From the first frame that sees it the core
// boils hard, then eases down to its idle motion (entrance.js boilAt); it never boils again in this mount.
function Core({ state, docked = false, boil = false, still = false, share = 1, glow = true }) {
  usePhaseRedraw(state, docked, boil, still)
  const boilStartRef = useRef(boil ? -1 : null)   // null: no boil; -1: start on the next frame; else the start
  const group = useRef()
  const points = useRef()
  const rtRef = useRef(0.85)   // smoothed ball outer radius (state-driven)
  const motionClockRef = useRef(null)
  const st = normalizeState(state)

  const sprite = useMemo(makeSprite, [])
  const tmp = useMemo(() => ({ v: new THREE.Vector3(), w: new THREE.Vector3() }), [])

  const data = useMemo(() => {
    const dir = new Float32Array(N * 3)
    const phase = new Float32Array(N)
    const speed = new Float32Array(N)
    const ballR = new Float32Array(N)  // radius inside the bubbling ball
    for (let i = 0; i < N; i++) {
      const theta = Math.random() * Math.PI * 2
      const phi = Math.acos(2 * Math.random() - 1)
      dir[i * 3]     = Math.sin(phi) * Math.cos(theta)
      dir[i * 3 + 1] = Math.sin(phi) * Math.sin(theta)
      dir[i * 3 + 2] = Math.cos(phi)
      phase[i]  = Math.random() * Math.PI * 2
      speed[i]  = 0.7 + Math.random() * 1.7
      ballR[i]  = 0.16 + Math.pow(Math.random(), 0.6) * 0.84  // normalized 0..1 fill of the ball
    }
    return { dir, phase, speed, ballR }
  }, [])

  const positions = useMemo(() => new Float32Array(N * 3), [])
  const colCyan = useParticleColor()

  useFrame((frame, dt) => {
    // The glow composer disables automatic clearing. Direct draws need a clean frame too.
    if (!glow) frame.gl.autoClear = true
    const d = Math.min(dt, 0.1)
    const t = frame.clock.elapsedTime
    if (boil && boilStartRef.current === null) boilStartRef.current = -1
    if (boilStartRef.current === -1) boilStartRef.current = t
    const b = boilStartRef.current === null ? 0 : boilAt(t - boilStartRef.current)
    if (boilStartRef.current !== null && b === 0 && t - boilStartRef.current > 1) boilStartRef.current = null

    const { dir, phase, speed, ballR } = data
    const pos = positions

    // ===== PARTICLES: state-driven bubbling ball =====
    const addedPhase = particlePhase(st, newPhase(st) ? performance.now() / 1000 : t, still)
    const sleeping = st === 'standby', writing = st === 'writing'
    const speedFactor = addedPhase ? addedPhase.speed : 1
    if (motionClockRef.current === null) motionClockRef.current = t
    else motionClockRef.current += d * speedFactor * (1 + 3.2 * b)
    const motionTime = motionClockRef.current

    // docked (chat): the ring sits in the corner and the cloud is a little smaller; main screen: centred and wider
    const cloudTarget = addedPhase ? addedPhase.radius : sleeping ? (docked ? 0.62 : 0.58) : (docked ? 1.18 : 1.5)
    rtRef.current = addedPhase && still ? cloudTarget : THREE.MathUtils.lerp(rtRef.current, cloudTarget, addedPhase ? 1 - 0.95 ** (dt * 60) : 0.05)
    const Rt = rtRef.current
    // Awake boil scales WITH the expanded radius.
    const bubbleAmp = (sleeping ? 0.17 : 0.10 + 0.08 * Rt) + 0.26 * b
    const waveAmp = 0.5

    if (group.current) {
      group.current.rotation.x = 0.3
      group.current.rotation.y += d * 0.07 * speedFactor  // gentle spin follows the selected state speed
      group.current.rotation.z = 0
      if (docked) {
        // Track the ring's REAL on-screen centre (canvas is full-screen here) so the ball
        // sits in the corner ring no matter how the ring is transformed/the window resizes.
        const orbEl = document.querySelector('[data-kalmex-orb]')
        let placed = false
        if (orbEl && frame.gl) {
          const rect = orbEl.getBoundingClientRect()
          if (rect.width > 0) {
            const cv = frame.gl.domElement.getBoundingClientRect()
            const sx = rect.left + rect.width / 2, sy = rect.top + rect.height / 2
            const ndcx = ((sx - cv.left) / cv.width) * 2 - 1
            const ndcy = -(((sy - cv.top) / cv.height) * 2 - 1)
            tmp.v.set(ndcx, ndcy, 0.5).unproject(frame.camera)
            const denom = tmp.v.z - frame.camera.position.z
            const sParam = Math.abs(denom) < 1e-5 ? 0 : -frame.camera.position.z / denom
            tmp.w.copy(frame.camera.position).addScaledVector(tmp.v.sub(frame.camera.position), sParam)
            group.current.position.lerp(tmp.w, 0.25) // smooth follow as the ring slides to the corner
            placed = true
          }
        }
        if (!placed) group.current.position.set(0, 0.10, 0)
      } else {
        group.current.position.set(0, 0, 0)          // main screen: dead-centre
      }
      group.current.scale.setScalar(0.55)
      group.current.updateMatrixWorld(true)
    }

    for (let i = 0; i < N; i++) {
      let r = ballR[i] * Rt + Math.sin(motionTime * speed[i] + phase[i]) * bubbleAmp
      if (writing) r += Math.sin(ballR[i] * 5.5 - motionTime * 5.0) * waveAmp
      else if (!sleeping) r += Math.sin(ballR[i] * 3.0 - motionTime * 1.7) * (waveAmp * 0.22)  // awake: slow breathing ripple
      if (b > 0) {
        // the boil: a fast churn through the whole ball, and bubbles that burst out of its surface
        r += Math.sin(motionTime * speed[i] * 2.3 + phase[i] * 3.0) * 0.16 * b
        const pop = Math.max(0, Math.sin(motionTime * speed[i] * 0.9 + phase[i] * 2.0))
        r += pop * pop * pop * pop * pop * pop * 0.42 * b * ballR[i]
      }
      // ease toward the wanted place, so a change of state is a movement
      for (let k = i * 3, end = k + 3; k < end; k++) pos[k] += (dir[k] * r - pos[k]) * 0.38
    }
    if (points.current) {
      points.current.geometry.attributes.position.needsUpdate = true
      points.current.geometry.setDrawRange(0, Math.round(N * share))
      // Keep the same point size when the glow pass is off. Enlarging the soft sprites blurs the cloud.
      points.current.material.size = sleeping ? 0.026 : 0.018
      points.current.material.opacity = sleeping ? 1.0 : 0.92
      points.current.material.color.copy(colCyan)
    }
  })

  return (
    <group ref={group}>
      <points ref={points}>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" count={N} array={positions} itemSize={3} />
        </bufferGeometry>
        <pointsMaterial size={0.026} map={sprite} color={colCyan} transparent opacity={0.95}
          sizeAttenuation depthWrite={false} blending={THREE.AdditiveBlending} alphaTest={0.01} />
      </points>
    </group>
  )
}

// still: draw on demand only, not every frame. Only "reduce motion" asks for that.
export default function KalmexCore3D({ state = 'idle', docked = false, still = false, boil = false }) {
  const [detail, setLevel, level] = useDetail()
  return (
    <div data-kalmex-core data-detail={level} style={{
      position: 'fixed', inset: 0, zIndex: 15, pointerEvents: 'none',
    }}>
      <OrbBoundary>
      <Canvas
        frameloop="demand"
        camera={{ position: [0, 0, 4.8], fov: 50 }}
        dpr={detail.dpr}
        gl={{ antialias: false, alpha: true, powerPreference: 'high-performance' }}
        style={{ pointerEvents: 'none' }}
        onCreated={({ gl, setFrameloop, invalidate }) => {
          // A lost context pauses the loop (and hides the canvas: a lost canvas paints white).
          const canvas = gl.domElement
          hideWhileLost(canvas, { name: 'orb' })
          canvas.addEventListener('webglcontextlost', (e) => {
            e.preventDefault()
            try { setFrameloop('never') } catch {}
          }, false)
          canvas.addEventListener('webglcontextrestored', () => {
            try { if (!document.hidden) { setFrameloop('demand'); invalidate() } } catch {}
          }, false)
        }}
      >
        <Core state={state} docked={docked} boil={boil} still={still} share={detail.share} glow={detail.glow} />
        {still ? null : <FrameTime level={level} onLevel={setLevel} />}
        {/* no edge smoothing (the default is 8 samples on the whole window): every point is a soft round picture without an edge */}
        {detail.glow ? (
          <EffectComposer multisampling={0}>
            <Bloom intensity={1.3} luminanceThreshold={0.18} luminanceSmoothing={0.9} mipmapBlur radius={0.62} />
          </EffectComposer>
        ) : null}
      </Canvas>
      </OrbBoundary>
    </div>
  )
}
