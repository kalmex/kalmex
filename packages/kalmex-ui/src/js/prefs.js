// Accessibility settings per person: text size, the calm high-contrast mode, reduced motion,
// captions, language and direction. Pure rules first, then one function that applies them to the page.

import { dirFor } from "./i18n.js";
import { prefsKey, readJSON, writeJSON } from "./store.js";

export const TEXT_SCALES = [1, 1.25, 1.5, 1.75, 2];

export const DEFAULT_PREFS = Object.freeze({
  textScale: 1,        // 1 = normal, 2 = 200%
  calm: "system",      // "system" follows the device's more-contrast setting; "on" | "off"
  motion: "system",    // "system" follows the device's reduced-motion setting; "reduce" | "full"
  captions: true,      // show captions for everything Kalmex says
  lang: "en",
  dir: "auto"          // "auto" from the language; "ltr" | "rtl" to force
});

/** Clean any stored or passed value into a valid settings object. */
export function normalizePrefs(input = {}) {
  const p = { ...DEFAULT_PREFS, ...(input && typeof input === "object" ? input : {}) };
  let s = Number(p.textScale);
  if (!Number.isFinite(s)) s = 1;
  s = Math.max(1, Math.min(2, s));
  return {
    textScale: Math.round(s * 100) / 100,
    calm: ["system", "on", "off"].includes(p.calm) ? p.calm : p.calm === true ? "on" : p.calm === false ? "off" : "system",
    motion: ["system", "reduce", "full"].includes(p.motion) ? p.motion : "system",
    captions: p.captions !== false,
    lang: typeof p.lang === "string" && /^[a-z]{2,3}([-_][A-Za-z0-9]{2,8})*$/.test(p.lang) ? p.lang : "en",
    dir: ["auto", "ltr", "rtl"].includes(p.dir) ? p.dir : "auto"
  };
}

/** What the page should actually do, given the settings and the device. */
export function effectivePrefs(prefs, device = {}) {
  const p = normalizePrefs(prefs);
  return {
    textScale: p.textScale,
    calm: p.calm === "on" || (p.calm === "system" && !!device.moreContrast),
    reduceMotion: p.motion === "reduce" || (p.motion === "system" && !!device.reduceMotion),
    captions: p.captions,
    lang: p.lang,
    dir: p.dir === "auto" ? dirFor(p.lang) : p.dir
  };
}

export function loadPrefs(storage, person) {
  return normalizePrefs(readJSON(storage, prefsKey(person)) || {});
}

export function savePrefs(storage, person, prefs) {
  return writeJSON(storage, prefsKey(person), normalizePrefs(prefs));
}

/** The device settings, read from the browser. */
export function readDevice(win = globalThis) {
  const mq = (q) => { try { return !!win.matchMedia && win.matchMedia(q).matches; } catch { return false; } };
  return {
    reduceMotion: mq("(prefers-reduced-motion: reduce)"),
    moreContrast: mq("(prefers-contrast: more)")
  };
}

/**
 * Apply settings to the page root. Sets data-k-calm, data-k-motion, data-k-captions, lang, dir and
 * --k-text-scale, then tells the kit's scripts (event "k:prefs" on the document).
 */
export function applyPrefs(prefs, { root = globalThis.document?.documentElement, device } = {}) {
  if (!root) return null;
  const e = effectivePrefs(prefs, device || readDevice());
  if (e.calm) root.setAttribute("data-k-calm", ""); else root.removeAttribute("data-k-calm");
  if (e.reduceMotion) root.setAttribute("data-k-motion", "reduce"); else root.removeAttribute("data-k-motion");
  root.setAttribute("data-k-captions", e.captions ? "on" : "off");
  root.setAttribute("lang", e.lang);
  root.setAttribute("dir", e.dir);
  root.style.setProperty("--k-text-scale", String(e.textScale));
  const doc = root.ownerDocument;
  if (doc && typeof doc.dispatchEvent === "function" && typeof CustomEvent === "function") {
    doc.dispatchEvent(new CustomEvent("k:prefs", { detail: e }));
  }
  return e;
}

/** Re-apply when the device settings change (someone turns on reduced motion while the app is open). */
export function watchDevice(onChange, win = globalThis) {
  if (!win.matchMedia) return () => {};
  const qs = ["(prefers-reduced-motion: reduce)", "(prefers-contrast: more)"].map((q) => win.matchMedia(q));
  const h = () => onChange(readDevice(win));
  qs.forEach((m) => m.addEventListener && m.addEventListener("change", h));
  return () => qs.forEach((m) => m.removeEventListener && m.removeEventListener("change", h));
}
