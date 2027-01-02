// The stage background: the moving waves behind every screen. Strength, speed and colors come from tokens.css.
// It stands still (one frame) when reduced motion or the calm mode is on, and stops while the tab is hidden or the
// canvas is off the screen. With software graphics there are no waves: even one full-screen shader can block the controls.

import { WAVES_VS, WAVES_FS } from "./waves-shader.js";
import { readFrom, BACKGROUND_SCHEMA, readColor, parseColor, lightShift } from "./settings.js";

const UNIFORMS = ["iResolution", "iFlow", "iShineTime", "iOpacity", "iCyanCount", "iGoldCount", "iOrbCenter", "iOrbRadius", "iCyanShift", "iGoldShift"];

/** How far the kit's cyan and gold lights are from the colors the waves were drawn for (tokens.css). */
function readLightShifts(root) {
  const color = (name) => parseColor(readColor(root, name));
  return {
    cyan: lightShift(color("--k-bg-cyan-drawn"), color("--k-bg-cyan")),
    gold: lightShift(color("--k-bg-gold-drawn"), color("--k-bg-gold"))
  };
}

function compile(gl, type, src) {
  const sh = gl.createShader(type);
  if (!sh) return null;                 // the context is lost (the browser ran out of WebGL contexts)
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    console.error("Kalmex waves: shader compile error", gl.getShaderInfoLog(sh));
    gl.deleteShader(sh);
    return null;
  }
  return sh;
}

/** true when this WebGL context is drawn in software (SwiftShader, llvmpipe, ...). */
function softwareRenderer(gl) {
  try {
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    const name = info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
    return /swiftshader|llvmpipe|softpipe|software/i.test(String(name || ""));
  } catch { return false; }
}

const rendererByDocument = new WeakMap();
/** Reuse the stage's capability check instead of creating another context behind queued draws. */
export function knownSoftwareRenderer(doc) {
  return rendererByDocument.get(doc) ?? null;
}

/**
 * Start the waves on a canvas. orb() -> { cx, cy, r } in screen pixels, or null: no light burst shines over the orb.
 * Returns the way to stop them, or null where there are none (no WebGL, a lost context, software graphics).
 */
export function createWaves(canvas, orb) {
  const doc = canvas.ownerDocument, root = doc.documentElement;
  const without = () => {
    root.setAttribute("data-k-waves", "unavailable-software");
    if (canvas.style) canvas.style.visibility = "hidden";
    return null;
  };
  // A previous stage on this page already checked the device. Do not allocate another context.
  if (knownSoftwareRenderer(doc) === true) return without();
  const gl = canvas.getContext("webgl", { premultipliedAlpha: true });
  // no WebGL, or a lost context (a browser keeps only so many): the screen goes on without waves
  if (!gl || (gl.isContextLost && gl.isContextLost())) return null;
  const software = softwareRenderer(gl);
  rendererByDocument.set(doc, software);
  if (software) {
    // Hide before releasing: a lost WebGL canvas can otherwise paint white. No shader is compiled
    // or submitted; software graphics must never queue decoration ahead of the screen's controls.
    without();
    try { gl.getExtension("WEBGL_lose_context")?.loseContext?.(); } catch { /* already lost */ }
    return null;
  }
  const vs = compile(gl, gl.VERTEX_SHADER, WAVES_VS);
  const fs = compile(gl, gl.FRAGMENT_SHADER, WAVES_FS);
  if (!vs || !fs) return null;
  const prog = gl.createProgram();
  if (!prog) return null;
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    console.error("Kalmex waves: link error", gl.getProgramInfoLog(prog));
    return null;
  }
  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const pos = gl.getAttribLocation(prog, "aVertexPosition");
  const U = {};
  for (const n of UNIFORMS) U[n] = gl.getUniformLocation(prog, n);

  let tokens = readFrom(root, BACKGROUND_SCHEMA);
  let lights = readLightShifts(root);
  let rafId = 0, destroyed = false, offscreen = false;
  const t0 = Date.now();
  let lastFrame = Date.now(), lastDraw = 0, frameNo = 0, flow = 0;
  let center = [0.5, 0.5], orbRadius = 120;

  const resize = () => {
    canvas.width = innerWidth;
    canvas.height = innerHeight;
    gl.viewport(0, 0, canvas.width, canvas.height);
    kick();
  };

  const still = () => tokens.run < 1 || root.getAttribute("data-k-motion") === "reduce";
  const running = () => !destroyed && !doc.hidden && !offscreen && !still();

  function draw(force) {
    const now = Date.now();
    flow += force ? 0 : Math.min((now - lastFrame) / 1000, 0.05);
    lastFrame = now;
    if (orb && (frameNo++ % 10) === 0) {
      const at = orb();
      if (at) {
        center = [at.cx / innerWidth, 1.0 - at.cy / innerHeight];
        orbRadius = at.r;
      }
    }
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.useProgram(prog);
    gl.uniform2f(U.iResolution, canvas.width, canvas.height);
    gl.uniform1f(U.iFlow, flow);
    gl.uniform1f(U.iShineTime, (now - t0) / 1000);
    gl.uniform1f(U.iOpacity, tokens.opacity);
    gl.uniform1f(U.iCyanCount, tokens.cyanLines);
    gl.uniform1f(U.iGoldCount, tokens.goldLines);
    gl.uniform2f(U.iOrbCenter, center[0], center[1]);
    gl.uniform1f(U.iOrbRadius, orbRadius);
    gl.uniform3f(U.iCyanShift, lights.cyan[0], lights.cyan[1], lights.cyan[2]);
    gl.uniform3f(U.iGoldShift, lights.gold[0], lights.gold[1], lights.gold[2]);
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.vertexAttribPointer(pos, 2, gl.FLOAT, false, 0, 0);
    gl.enableVertexAttribArray(pos);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  function loop() {
    rafId = 0;
    if (!running()) return;
    const budget = 1000 / Math.max(1, tokens.fps);
    if (performance.now() - lastDraw >= budget - 1) {
      lastDraw = performance.now();
      draw(false);
    }
    rafId = requestAnimationFrame(loop);
  }

  function kick() {
    if (destroyed) return;
    if (running()) { if (!rafId) { lastFrame = Date.now(); rafId = requestAnimationFrame(loop); } }
    else { if (rafId) cancelAnimationFrame(rafId); rafId = 0; if (!doc.hidden && !offscreen) draw(true); }
  }

  const onPrefs = () => { tokens = readFrom(root, BACKGROUND_SCHEMA); lights = readLightShifts(root); kick(); };
  addEventListener("resize", resize);
  doc.addEventListener("k:prefs", onPrefs);
  doc.addEventListener('visibilitychange', kick);
  const observer = typeof IntersectionObserver === 'function' ? new IntersectionObserver(entries => {
    offscreen = !entries[0].isIntersecting;
    kick();
  }) : null;
  if (observer) observer.observe(canvas);
  resize();

  return () => {
    destroyed = true;
    if (rafId) cancelAnimationFrame(rafId);
    removeEventListener("resize", resize);
    doc.removeEventListener("k:prefs", onPrefs);
    doc.removeEventListener('visibilitychange', kick);
    if (observer) observer.disconnect();
    // Give the WebGL context back once the canvas has left the page: a browser keeps only a few, and an
    // old one held on to makes it drop a newer one (Safari's engine first). A canvas still on the page
    // (React starting the same component again) keeps its context for the next start.
    setTimeout(() => {
      if (canvas.isConnected === false) {
        try { const lose = gl.getExtension("WEBGL_lose_context"); if (lose) lose.loseContext(); } catch { /* already gone */ }
      }
    }, 0);
  };
}
