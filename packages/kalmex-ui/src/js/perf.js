// Frame-rate measurement, used by the speed check (at least 50 frames a second while scrolling with
// the live background running). Pure summary math plus a small browser runner.

/** Summarize frame intervals (ms). */
export function summarizeFrames(intervals) {
  const n = intervals.length;
  if (!n) return { frames: 0, fps: 0, avgMs: 0, p95Ms: 0, worstMs: 0, slowFrames: 0 };
  const total = intervals.reduce((a, b) => a + b, 0);
  const sorted = [...intervals].sort((a, b) => a - b);
  const p95 = sorted[Math.min(n - 1, Math.floor(n * 0.95))];
  return {
    frames: n,
    fps: Math.round((1000 * n / total) * 10) / 10,
    avgMs: Math.round((total / n) * 100) / 100,
    p95Ms: Math.round(p95 * 100) / 100,
    worstMs: Math.round(sorted[n - 1] * 100) / 100,
    slowFrames: intervals.filter((x) => x > 1000 / 50).length
  };
}

/**
 * Measure frames for duration ms. If scroll is true the page scrolls down and up while measuring;
 * scrollTargets (elements) are scrolled too. Resolves with summarizeFrames(...).
 */
export function measureFrames({ duration = 4000, scroll = true, scrollTargets = [] } = {}) {
  return new Promise((resolve) => {
    const intervals = [];
    let start = 0, prev = 0;
    const maxY = Math.max(0, document.documentElement.scrollHeight - innerHeight);
    const step = (t) => {
      if (!start) { start = prev = t; requestAnimationFrame(step); return; }
      intervals.push(t - prev);
      prev = t;
      const k = (t - start) / duration;
      if (scroll) {
        const wave = 0.5 - 0.5 * Math.cos(k * Math.PI * 2);
        scrollTo(0, Math.round(maxY * wave));
        for (const el of scrollTargets) el.scrollTop = Math.round((el.scrollHeight - el.clientHeight) * wave);
      }
      if (t - start < duration) requestAnimationFrame(step);
      else resolve(summarizeFrames(intervals));
    };
    requestAnimationFrame(step);
  });
}
