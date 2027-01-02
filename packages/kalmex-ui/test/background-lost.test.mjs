// The stage background never takes a screen down: with no WebGL, or a WebGL context the browser has
// already lost (it keeps only so many), the waves step aside and the screen draws without them.
import test from "node:test";
import assert from "node:assert/strict";
import { createWaves, knownSoftwareRenderer } from "../src/js/background.js";

const canvasWith = (gl) => ({ getContext: () => gl, ownerDocument: { documentElement: {} } });

test("no WebGL: no waves", () => {
  assert.equal(createWaves(canvasWith(null)), null);
});

test("a lost context: no throw, no waves", () => {
  const lost = { isContextLost: () => true, createShader() { throw new Error("must not be called"); } };
  assert.equal(createWaves(canvasWith(lost)), null);
});

test("a context lost while starting (createShader gives nothing): no throw, no waves", () => {
  const calls = [];
  const gl = {
    VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, isContextLost: () => false,
    createShader: () => null,
    shaderSource: (sh) => { calls.push("shaderSource"); if (!sh) throw new TypeError("Argument 1 must be a WebGLShader"); }
  };
  assert.equal(createWaves(canvasWith(gl)), null);
  assert.deepEqual(calls, []);
});

test("a stopped background gives its WebGL context back once its canvas has left the page", async () => {
  const lost = [];
  const gl = new Proxy({
    VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, COMPILE_STATUS: 3, LINK_STATUS: 4, ARRAY_BUFFER: 5, STATIC_DRAW: 6, COLOR_BUFFER_BIT: 7,
    isContextLost: () => false,
    createShader: () => ({}), createProgram: () => ({}), createBuffer: () => ({}),
    getShaderParameter: () => true, getProgramParameter: () => true, getAttribLocation: () => 0, getUniformLocation: () => ({}),
    getExtension: (name) => (name === "WEBGL_lose_context" ? { loseContext: () => lost.push(name) } : null)
  }, { get: (t, k) => (k in t ? t[k] : () => {}) });
  const style = { getPropertyValue: () => "" };
  const doc = { documentElement: { getAttribute: () => null }, addEventListener() {}, removeEventListener() {}, defaultView: { getComputedStyle: () => style } };
  const g = globalThis;
  const saved = { innerWidth: g.innerWidth, innerHeight: g.innerHeight, addEventListener: g.addEventListener, removeEventListener: g.removeEventListener,
    requestAnimationFrame: g.requestAnimationFrame, cancelAnimationFrame: g.cancelAnimationFrame, getComputedStyle: g.getComputedStyle };
  Object.assign(g, { innerWidth: 800, innerHeight: 600, addEventListener() {}, removeEventListener() {}, requestAnimationFrame: () => 1, cancelAnimationFrame() {}, getComputedStyle: () => style });
  try {
    const make = () => ({ getContext: () => gl, ownerDocument: doc, isConnected: true, width: 0, height: 0 });
    const kept = make();
    createWaves(kept)();                       // still on the page (started again): keeps its context
    await new Promise((r) => setTimeout(r, 5));
    assert.deepEqual(lost, []);
    const gone = make();
    const stop = createWaves(gone);
    gone.isConnected = false;                          // taken off the page
    stop();
    await new Promise((r) => setTimeout(r, 5));
    assert.deepEqual(lost, ["WEBGL_lose_context"]);
  } finally {
    Object.assign(g, saved);
  }
});

// Software decoration never compiles a shader, draws a frame, or allocates a second context.
test("software renderer uses the no-waves fallback and remembers the result", () => {
  let contexts = 0, lost = 0;
  const doc = { documentElement: { setAttribute() {} } };
  const gl = {
    getExtension: (name) => name === "WEBGL_lose_context" ? { loseContext: () => lost++ } : { UNMASKED_RENDERER_WEBGL: 1 },
    getParameter: () => "ANGLE (SwiftShader Device)",
    createShader() { throw new Error("software must not compile the wave shader"); },
  };
  const make = () => ({ style: {}, ownerDocument: doc, getContext: () => { contexts++; return gl; } });
  const first = make();
  assert.equal(knownSoftwareRenderer(doc), null);
  assert.equal(createWaves(first), null);
  assert.equal(knownSoftwareRenderer(doc), true);
  assert.equal(first.style.visibility, "hidden");
  assert.equal(lost, 1);
  const second = make();
  assert.equal(createWaves(second), null);
  assert.equal(second.style.visibility, "hidden");
  assert.equal(contexts, 1);
});
