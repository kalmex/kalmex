// The stage background: the moving waves from the main-screen HUD, drawn behind every screen.
// Same shader and the same controls as the original component (voice, gold, accents, opacity,
// frame budget, system-check rings, orb center). Its strength and speed come from tokens.css.
// It pauses (one still frame) when reduced motion or the calm mode is on and while the tab is hidden.
// Software WebGL uses the no-waves fallback: even one full-screen shader can block the controls.

import { WAVES_VS, WAVES_FS } from "./waves-shader.js";
import { readFrom, BACKGROUND_SCHEMA, readColor, parseColor, lightShift } from "./settings.js";

const UNIFORMS = [
  "iResolution", "iFlow", "iShineTime", "iVoiceIntensity", "iGold", "iViolet", "iAccents", "iOpacity",
  "iCyanCount", "iGoldCount", "iWaveThickness", "iWaveGlow", "iShaderStrength", "iWaveDefinition",
  "iWaveAmplitude", "iWaveSpread", "iSparkleDensity", "iSparkleBrightness", "iDustAmount", "iDustSize",
  "iDustDistance", "iDustSpeed", "iWaveOrbRadius", "iWaveCenter", "iWaveLevel", "iWaveBurst",
  "iWavePhase", "iWaveActive", "iWaveRing", "iFieldOpen", "iCyanShift", "iGoldShift"
];

/** How far the kit's cyan and gold lights are from the colors the waves were drawn for (tokens.css). */
export function readLightShifts(root) {
  const color = (name) => parseColor(readColor(root, name));
  return {
    cyan: lightShift(color("--k-bg-cyan-drawn"), color("--k-bg-cyan")),
    gold: lightShift(color("--k-bg-gold-drawn"), color("--k-bg-gold"))
  };
}

/** The look the original used when no design overrides are given. */
export const WAVE_DESIGN = Object.freeze({
  waveThickness: 1, waveGlow: 1, shaderStrength: 1, waveDefinition: 1, waveAmplitude: 1, waveSpread: 1,
  waveSparkleDensity: 1, waveSparkleBrightness: 1, waveDustAmount: 0, waveDustSize: 1.5,
  waveDustDistance: 0, waveDustSpeed: 1, waveIdleSpeed: 1, waveListeningSpeed: 1, waveSpeakingSpeed: 1
});

const IDLE_STAGE = Object.freeze({ live: false, level: 0, burst: 0, ring: 0, open: 1 });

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

/**
 * Start the waves on a canvas. Options (all optional):
 *   voiceActive, gold, accents, violet (0..1), visualState ("idle" | "listening" | "speaking"),
 *   design (overrides of WAVE_DESIGN), waveStage() -> { live, level, burst, ring, open },
 *   orb() -> { cx, cy, r } in screen pixels, root (element whose tokens are read).
 * Returns a controller; when WebGL is missing it returns a controller that does nothing.
 */
/** true when this WebGL context is drawn in software (SwiftShader, llvmpipe, ...). */
export function softwareRenderer(gl) {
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

export function createWaves(canvas, options = {}) {
  const o = { voiceActive: false, gold: false, accents: true, violet: 0, visualState: "idle", ...options };
  const root = o.root || canvas.ownerDocument.documentElement;
  const noop = {
    ok: false, set() {}, pause() {}, resume() {}, refresh() {}, destroy() {},
    isRunning: () => false, stats: () => ({ frames: 0 })
  };
  const fallback = () => {
    root.setAttribute("data-k-waves", "unavailable-software");
    if (canvas.style) canvas.style.visibility = "hidden";
    return noop;
  };
  // A previous stage on this page already checked the device. Do not allocate another context.
  if (!o.moving && knownSoftwareRenderer(canvas.ownerDocument) === true) return fallback();
  const gl = canvas.getContext("webgl", { premultipliedAlpha: true });
  // no WebGL, or a lost context (a browser keeps only so many): the screen goes on without waves
  if (!gl || (gl.isContextLost && gl.isContextLost())) return noop;
  const detectedSoftware = softwareRenderer(gl);
  rendererByDocument.set(canvas.ownerDocument, detectedSoftware);
  if (detectedSoftware && !o.moving) {
    // Hide before releasing: a lost WebGL canvas can otherwise paint white. No shader is compiled
    // or submitted; software graphics must never queue decoration ahead of the screen's controls.
    const result = fallback();
    try { gl.getExtension("WEBGL_lose_context")?.loseContext?.(); } catch { /* already lost */ }
    return result;
  }
  const vs = compile(gl, gl.VERTEX_SHADER, WAVES_VS);
  const fs = compile(gl, gl.FRAGMENT_SHADER, WAVES_FS);
  if (!vs || !fs) return noop;
  const prog = gl.createProgram();
  if (!prog) return noop;
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    console.error("Kalmex waves: link error", gl.getProgramInfoLog(prog));
    return noop;
  }
  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const pos = gl.getAttribLocation(prog, "aVertexPosition");
  const U = {};
  for (const n of UNIFORMS) U[n] = gl.getUniformLocation(prog, n);

  let tokens = readFrom(root, BACKGROUND_SCHEMA);
  let lights = readLightShifts(root);
  let paused = false, rafId = 0, destroyed = false, frames = 0;
  const doc = canvas.ownerDocument;
  let offscreen = false;
  const t0 = Date.now();
  let lastFrame = Date.now(), lastDraw = 0, frameNo = 0;
  let flow = 0, voice = 0, goldNow = o.gold ? 1 : 0, phase = 0;
  const center = [0.5, 0.5];
  let orbRadius = 120;

  const resize = () => {
    canvas.width = innerWidth;
    canvas.height = innerHeight;
    gl.viewport(0, 0, canvas.width, canvas.height);
    kick();
  };

  const still = () => tokens.run < 1 || root.getAttribute("data-k-motion") === "reduce";
  function running() { return !destroyed && !paused && !doc.hidden && !offscreen && !still(); }

  function draw(force) {
    const now = Date.now();
    const dt = force ? 0 : Math.min((now - lastFrame) / 1000, 0.05);
    lastFrame = now;
    const rate = (o.voiceActive ? 1 : 0) > voice ? dt * 2.0 : dt * 0.67;
    voice += ((o.voiceActive ? 1 : 0) - voice) * Math.min(rate * 4, 1);
    const st = (o.waveStage && o.waveStage()) || IDLE_STAGE;
    const drive = st.live ? Math.min(1.6, (st.ring ?? 0) * 0.55 + (st.burst || 0) * 1.45) : 0;
    const intensity = Math.max(voice, drive);
    const d = { ...WAVE_DESIGN, ...(o.design || {}) };
    const flowSpeed = o.visualState === "speaking" ? d.waveSpeakingSpeed : o.visualState === "listening" ? d.waveListeningSpeed : d.waveIdleSpeed;
    flow += dt * (1.0 + intensity * 2.4) * flowSpeed;
    goldNow += ((o.gold ? 1 : 0) - goldNow) * Math.min(dt * 3, 1);
    phase += dt * (0.55 + (st.ring ?? 0) * 1.3 + (st.burst || 0) * 3.2);
    if (o.orb && (frameNo++ % 10) === 0) {
      const orb = o.orb();
      if (orb) {
        center[0] = orb.cx / innerWidth;
        center[1] = 1.0 - orb.cy / innerHeight;
        orbRadius = orb.r;
      }
    }
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.useProgram(prog);
    gl.uniform2f(U.iResolution, canvas.width, canvas.height);
    gl.uniform1f(U.iFlow, flow);
    gl.uniform1f(U.iShineTime, (now - t0) / 1000);
    const f = {
      iVoiceIntensity: intensity, iGold: goldNow, iViolet: o.violet || 0, iAccents: o.accents ? 1 : 0,
      iOpacity: tokens.opacity, iCyanCount: tokens.cyanLines, iGoldCount: tokens.goldLines,
      iWaveThickness: d.waveThickness, iWaveGlow: d.waveGlow, iShaderStrength: d.shaderStrength,
      iWaveDefinition: d.waveDefinition, iWaveAmplitude: d.waveAmplitude, iWaveSpread: d.waveSpread,
      iSparkleDensity: d.waveSparkleDensity, iSparkleBrightness: d.waveSparkleBrightness,
      iDustAmount: d.waveDustAmount, iDustSize: d.waveDustSize, iDustDistance: d.waveDustDistance,
      iDustSpeed: d.waveDustSpeed, iWaveOrbRadius: orbRadius,
      iWaveLevel: st.live ? st.level || 0 : 0, iWaveBurst: st.live ? st.burst || 0 : 0, iWavePhase: phase,
      iWaveActive: st.live ? 1 : 0, iWaveRing: st.live ? st.ring ?? 0 : 0, iFieldOpen: st.live ? st.open ?? 0 : 1
    };
    for (const k in f) gl.uniform1f(U[k], f[k]);
    gl.uniform2f(U.iWaveCenter, center[0], center[1]);
    gl.uniform3f(U.iCyanShift, lights.cyan[0], lights.cyan[1], lights.cyan[2]);
    gl.uniform3f(U.iGoldShift, lights.gold[0], lights.gold[1], lights.gold[2]);
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.vertexAttribPointer(pos, 2, gl.FLOAT, false, 0, 0);
    gl.enableVertexAttribArray(pos);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    frames++;
  }

  function loop() {
    rafId = 0;
    if (!running()) return;
    const budget = 1000 / Math.max(1, tokens.fps);
    if (!document.hidden && performance.now() - lastDraw >= budget - 1) {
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
  canvas.ownerDocument.addEventListener("k:prefs", onPrefs);
  doc.addEventListener('visibilitychange', kick);
  const observer = typeof IntersectionObserver === 'function' ? new IntersectionObserver(entries => {
    offscreen = !entries[0].isIntersecting;
    kick();
  }) : null;
  if (observer) observer.observe(canvas);
  resize();

  return {
    ok: true,
    /** Change any option: voiceActive, gold, accents, violet, visualState, design, waveStage, orb. */
    set(next) { Object.assign(o, next); if (!running()) draw(true); },
    pause() { paused = true; kick(); },
    resume() { paused = false; kick(); },
    /** Re-read tokens.css values (after a settings change). */
    refresh: onPrefs,
    isRunning: running,
    stats: () => ({ frames }),
    destroy() {
      destroyed = true;
      if (rafId) cancelAnimationFrame(rafId);
      removeEventListener("resize", resize);
      canvas.ownerDocument.removeEventListener("k:prefs", onPrefs);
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
    }
  };
}
