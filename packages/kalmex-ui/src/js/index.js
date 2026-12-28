// Kalmex interface kit: one entry point. Load tokens.css and kit.css, then call mountKit() once per page.

export * from "./geometry.js";
export * from "./settings.js";
export * from "./grid.js";
export * from "./store.js";
export * from "./i18n.js";
export * from "./prefs.js";
export * from "./frame.js";
export * from "./lights.js";
export * from "./parts.js";
export * from "./deck.js";
export * from "./notices.js";
export * from "./spark.js";
export * from "./background.js";
export * from "./icons.js";
export * from "./marks.js";
export * from "./perf.js";

import { defaultStorage } from "./store.js";
import { loadPrefs, savePrefs, normalizePrefs, applyPrefs, watchDevice } from "./prefs.js";
import { watchFrames, refreshFrames, stopWatching } from "./frame.js";
import { readMotion, startLights, stopLights } from "./lights.js";
import { createWaves } from "./background.js";

export const KIT_VERSION = "0.1.0";

/**
 * Start the kit on a page: applies the person's accessibility settings, frames every ".k" part (now
 * and later), runs the travelling lights and, when a canvas is given, the wave background.
 * options: { person, storage, background: canvas element | null, prefs: overrides, waves: options }
 * Returns { prefs, setPrefs(patch), refresh(), waves, destroy() }.
 */
export function mountKit(options = {}) {
  const doc = options.document || document;
  const storage = options.storage || defaultStorage();
  const person = options.person || "anon";
  let prefs = normalizePrefs({ ...loadPrefs(storage, person), ...(options.prefs || {}) });

  const onPrefs = () => {
    readMotion();
    refreshFrames();
    startLights();
  };
  doc.addEventListener("k:prefs", onPrefs);
  const visibility = () => {
    doc.documentElement.toggleAttribute('data-k-hidden', doc.hidden);
    if (doc.hidden) stopLights(); else startLights();
  };
  doc.addEventListener('visibilitychange', visibility);
  applyPrefs(prefs, { root: doc.documentElement });
  watchFrames(doc);
  startLights();
  const unwatchDevice = watchDevice(() => applyPrefs(prefs, { root: doc.documentElement }));
  if (doc.fonts && doc.fonts.ready) doc.fonts.ready.then(() => refreshFrames());

  const canvas = options.background || null;
  const waves = canvas ? createWaves(canvas, options.waves || {}) : null;

  if (options.checkMainAction !== false) {
    queueMicrotask(() => {
      const mains = [...doc.querySelectorAll(".k-btn--main")].filter((b) => b.offsetParent !== null);
      if (mains.length > 1) console.warn(`Kalmex kit: ${mains.length} main (gold) actions on this screen; the rule is one.`);
    });
  }

  return {
    get prefs() { return { ...prefs }; },
    /** Change the person's settings (saved per person) and apply them everywhere. */
    setPrefs(patch) {
      prefs = normalizePrefs({ ...prefs, ...patch });
      savePrefs(storage, person, prefs);
      return applyPrefs(prefs, { root: doc.documentElement });
    },
    /** Re-read every kit setting after tokens.css values changed while the page is open. */
    refresh() { return applyPrefs(prefs, { root: doc.documentElement }); },
    waves,
    destroy() {
      doc.removeEventListener("k:prefs", onPrefs);
      doc.removeEventListener('visibilitychange', visibility);
      doc.documentElement.removeAttribute('data-k-hidden');
      unwatchDevice();
      stopLights();
      stopWatching();
      if (waves) waves.destroy();
    }
  };
}
