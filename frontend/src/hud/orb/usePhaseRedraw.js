import { useEffect, useRef } from 'react'
import { useFrame, useThree } from '@react-three/fiber'

// One demand-driven canvas. While it shows, the cloud moves at the screen's own rate, resting or working: fewer pictures
// are seen as jumps (ten a second was a try to spare the graphics card). It rests only when nobody is to see it move:
// a hidden page, or reduced motion. A window over the screen does not stop it (orbDetail.js lowers the cost instead).
export function usePhaseRedraw(phase, docked, boil, still) {
  const invalidate = useThree(state => state.invalidate)
  const setFrameloop = useThree(state => state.setFrameloop)
  const gl = useThree(state => state.gl)
  const movingUntil = useRef(0)

  useEffect(() => {
    const visibility = () => {
      if (document.hidden) setFrameloop('never')
      else if (!gl.getContext().isContextLost()) {
        setFrameloop('demand')
        invalidate()
      }
    }
    if (document.hidden) visibility()
    document.addEventListener('visibilitychange', visibility)
    return () => {
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [gl, invalidate, setFrameloop])

  useEffect(() => {
    movingUntil.current = performance.now() + 750
    if (still) {
      // motion is off: the cloud still has to reach the ring's new place, then it rests
      let frame = 0
      const settle = () => {
        if (!document.hidden) invalidate()
        if (performance.now() < movingUntil.current) frame = requestAnimationFrame(settle)
      }
      settle()
      return () => cancelAnimationFrame(frame)
    }
    return undefined
  }, [docked, still, invalidate])

  useEffect(() => {
    if (!document.hidden) invalidate()
  }, [phase, docked, boil, still, invalidate])

  useFrame(() => { if (!still && !document.hidden) invalidate() })
}
