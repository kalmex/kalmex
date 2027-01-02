// The stage background for React: the moving waves behind every screen. Its strength and speed come from tokens.css; it
// stands still with reduced motion and in the calm mode.
// The waves start right after the screen's first frame is on screen: setting up their shader takes the
// main thread a while on a slow phone, and the screen should not wait for its background.
import { useEffect, useRef } from "react";
import { createWaves } from "../js/index.js";

/** orb: where the orb stands, so no light burst shines over it (createWaves). Read once, when the waves start. */
export function StageBackground({ orb }) {
  const canvas = useRef(null);
  useEffect(() => {
    if (typeof requestAnimationFrame !== "function") return undefined;   // rendered without a screen
    let stop = null, timer = 0;
    const frame = requestAnimationFrame(() => {
      timer = setTimeout(() => { if (canvas.current) stop = createWaves(canvas.current, orb); }, 0);
    });
    return () => { cancelAnimationFrame(frame); clearTimeout(timer); stop?.(); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return <canvas ref={canvas} className="k-waves" aria-hidden="true" />;
}
