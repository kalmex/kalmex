// The stage background for React: the moving waves behind every screen. Same behavior inputs as the
// main-screen HUD waves (voice, gold, accents, violet, visual state, system-check rings, orb); its
// strength and frame budget come from tokens.css. Pauses with reduced motion and the calm mode.
// The waves start right after the screen's first frame is on screen: setting up their shader takes the
// main thread a while on a slow phone, and the screen should not wait for its background.
import React, { useEffect, useRef } from "react";
import { createWaves } from "../js/index.js";

export function StageBackground({ voiceActive = false, gold = false, accents = true, violet = 0, visualState = "idle", design, waveStage, orb, onReady }) {
  const canvas = useRef(null);
  const waves = useRef(null);
  const latest = useRef(null);
  latest.current = { voiceActive, gold, accents, violet, visualState, design, waveStage, orb };
  useEffect(() => {
    if (typeof requestAnimationFrame !== "function") return undefined;   // rendered without a screen
    let w = null, timer = 0;
    const frame = requestAnimationFrame(() => {
      timer = setTimeout(() => {
        if (!canvas.current) return;
        w = createWaves(canvas.current, latest.current);
        waves.current = w;
        if (onReady) onReady(w);
      }, 0);
    });
    return () => { cancelAnimationFrame(frame); clearTimeout(timer); if (w) w.destroy(); waves.current = null; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (waves.current) waves.current.set({ voiceActive, gold, accents, violet, visualState, design, waveStage, orb });
  }, [voiceActive, gold, accents, violet, visualState, design, waveStage, orb]);
  return <canvas ref={canvas} className="k-waves" aria-hidden="true" />;
}
