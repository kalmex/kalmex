// What the page follows: its language, and what the person set on the device (less motion, more contrast).

import { dirFor } from "./i18n.js";

const MORE_CONTRAST = "(prefers-contrast: more)", LESS_MOTION = "(prefers-reduced-motion: reduce)";
const asked = (query) => { try { return globalThis.matchMedia(query).matches; } catch { return false; } };

/**
 * Write them on the page root: lang, dir, data-k-calm (the calm high-contrast mode) and data-k-motion. Then tell the
 * kit's scripts (event "k:prefs" on the document).
 */
export function applyPrefs(lang, root = document.documentElement) {
  root.toggleAttribute("data-k-calm", asked(MORE_CONTRAST));
  if (asked(LESS_MOTION)) root.setAttribute("data-k-motion", "reduce"); else root.removeAttribute("data-k-motion");
  root.setAttribute("lang", lang);
  root.setAttribute("dir", dirFor(lang));
  root.ownerDocument.dispatchEvent(new CustomEvent("k:prefs"));
}

/** Calls back when the person changes them on the device while the page is open. Returns the way to stop. */
export function watchDevice(onChange) {
  if (!globalThis.matchMedia) return () => {};
  const queries = [LESS_MOTION, MORE_CONTRAST].map((query) => globalThis.matchMedia(query));
  queries.forEach((m) => m.addEventListener?.("change", onChange));
  return () => queries.forEach((m) => m.removeEventListener?.("change", onChange));
}
