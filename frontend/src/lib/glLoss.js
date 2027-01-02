import { knownSoftwareRenderer } from "@kalmex/ui"

// A WebGL canvas that loses its drawing must never show as a white sheet. A context is lost under graphics-card pressure, at
// a GPU reset, or when too many WebGL canvases are open at once (Chrome then drops the oldest), and Chrome paints such a
// canvas white. So while it is lost it is hidden, and it shows again when the browser hands the context back. The loss is
// also marked restorable (preventDefault): without that it is permanent. Drawing again after it is the canvas's own job.
export function hideWhileLost(canvas, { name = 'canvas', onLost, onRestored } = {}) {
  if (!canvas || typeof canvas.addEventListener !== 'function') return () => {}
  const lost = (e) => {
    try { e.preventDefault() } catch (_) {}
    canvas.style.visibility = 'hidden'
    try { console.warn(`[gl] ${name}: drawing lost - hidden until it comes back (a lost canvas shows white)`) } catch (_) {}
    if (onLost) onLost(e)
  }
  const restored = (e) => {
    canvas.style.visibility = ''
    try { console.warn(`[gl] ${name}: drawing restored - shown again`) } catch (_) {}
    if (onRestored) onRestored(e)
  }
  canvas.addEventListener('webglcontextlost', lost, false)
  canvas.addEventListener('webglcontextrestored', restored, false)
  return () => {
    canvas.removeEventListener('webglcontextlost', lost, false)
    canvas.removeEventListener('webglcontextrestored', restored, false)
  }
}

const SOFTWARE_GL = /swiftshader|llvmpipe|softpipe|software/i
/** true where WebGL is drawn in software (no graphics card) or missing: the probe canvas is never shown and
 *  its context is released at once. */
let softwareAnswer = null
export function softwareWebGL() {
  const known = typeof document === 'undefined' ? null : knownSoftwareRenderer(document)
  if (known !== null) return known
  if (softwareAnswer === null) softwareAnswer = probeWebGL()
  return softwareAnswer
}
function probeWebGL() {
  try {
    const gl = document.createElement('canvas').getContext('webgl')
    if (!gl) return true
    const info = gl.getExtension('WEBGL_debug_renderer_info')
    const name = info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER)
    const lose = gl.getExtension('WEBGL_lose_context')
    if (lose) lose.loseContext()
    return SOFTWARE_GL.test(String(name || ''))
  } catch { return true }
}
