import { knownSoftwareRenderer } from "@kalmex/ui"

// glLoss.js - a WebGL canvas that loses its drawing must NEVER show as a white sheet (2026-10-09).
//
// Measured (offscreen Chrome, 2026-10-09): when a canvas's WebGL context is lost - graphics-card pressure,
// a GPU reset, or too many WebGL canvases open at once (Chrome then drops the OLDEST) - Chrome paints that
// a white page: her fog canvas had lost its context while her figure's canvas kept drawing on top of it.
//
// One home for the rule: while a canvas is lost it is HIDDEN, so the layers under it show (a dark room,
// never a white wall); when the browser hands the context back it shows again. Every WebGL canvas in the
// app attaches this once. It also marks the loss restorable (preventDefault) - without that a loss is
// permanent. Rebuilding what the canvas draws after a restore stays each owner's job (onRestored).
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

/** A canvas that is already lost when its owner first looks (it mounted on a dead context): hide it now. */
export function hideIfLost(canvas, gl) {
  if (canvas && gl && typeof gl.isContextLost === 'function' && gl.isContextLost()) canvas.style.visibility = 'hidden'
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
