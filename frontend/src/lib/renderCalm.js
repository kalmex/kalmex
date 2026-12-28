// [perf] Tier B Step 1 - a dead-simple module flag meaning "a reply is streaming OR Kalmex is speaking".
// The always-on WebGL/rAF loops (KalmexCore3D orb, ShaderBackground golden waves) read it and throttle their
// per-frame work while it's true, so they stop occupying the main thread and starving the WebSocket
// onmessage queue that delivers audio. Chat.jsx sets it; the render loops read it. Module-level (not a
// prop) so it crosses the react-three-fiber <Canvas> boundary without prop-drilling. Idle look is unchanged.
let _calm = false
export function setRenderCalm(v) { _calm = !!v }
export function isRenderCalm() { return _calm }
