// Kalmex interface kit: one entry point. Load tokens.css and kit.css, then call mountKit() once per page.

export * from "./geometry.js";
export * from "./settings.js";
export * from "./i18n.js";
export * from "./prefs.js";
export * from "./frame.js";
export * from "./lights.js";
export * from "./notices.js";
export * from "./background.js";
export * from "./icons.js";
export * from "./marks.js";

import { applyPrefs, watchDevice } from "./prefs.js";
import { watchFrames, refreshFrames, stopWatching } from "./frame.js";
import { readMotion, startLights, stopLights } from "./lights.js";

/**
 * Start the kit on a page: applies the language and the device's settings, frames every ".k" part (now and later) and
 * runs the travelling lights. Returns the way to stop it.
 */
export function mountKit(lang = "en") {
  const doc = document;
  const apply = () => applyPrefs(lang);
  const onPrefs = () => {
    readMotion();
    refreshFrames();
    startLights();
  };
  const visibility = () => {
    doc.documentElement.toggleAttribute('data-k-hidden', doc.hidden);
    if (doc.hidden) stopLights(); else startLights();
  };
  doc.addEventListener("k:prefs", onPrefs);
  doc.addEventListener('visibilitychange', visibility);
  apply();
  watchFrames(doc);
  startLights();
  const unwatchDevice = watchDevice(apply);
  if (doc.fonts && doc.fonts.ready) doc.fonts.ready.then(() => refreshFrames());
  queueMicrotask(() => {
    const mains = [...doc.querySelectorAll(".k-btn--main")].filter((b) => b.offsetParent !== null);
    if (mains.length > 1) console.warn(`Kalmex kit: ${mains.length} main (gold) actions on this screen; the rule is one.`);
  });
  return () => {
    doc.removeEventListener("k:prefs", onPrefs);
    doc.removeEventListener('visibilitychange', visibility);
    doc.documentElement.removeAttribute('data-k-hidden');
    unwatchDevice();
    stopLights();
    stopWatching();
  };
}
