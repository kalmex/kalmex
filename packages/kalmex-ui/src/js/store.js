// Saving per person: window layouts and accessibility settings. The storage is swappable
// (browser storage by default; the app can pass its own that syncs to the person's account).

export const STORE_VERSION = "v1";

/** A storage that keeps values in memory (tests, private windows, or when browser storage is blocked). */
export function memoryStorage() {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => { m.set(k, String(v)); },
    removeItem: (k) => { m.delete(k); }
  };
}

/** The browser's storage when it works, memory otherwise. */
export function defaultStorage() {
  try {
    const s = globalThis.localStorage;
    const probe = "__kalmex_probe__";
    s.setItem(probe, "1");
    s.removeItem(probe);
    return s;
  } catch {
    return memoryStorage();
  }
}

const clean = (v, fallback) => String(v ?? fallback).replace(/[^\w.@-]/g, "_") || fallback;

/** Key for one person's layout of one screen. */
export function layoutKey({ screen = "home", person = "anon" } = {}) {
  return `kalmex:layout:${STORE_VERSION}:${clean(screen, "home")}:${clean(person, "anon")}`;
}

/** Key for one person's accessibility settings. */
export function prefsKey(person = "anon") {
  return `kalmex:prefs:${STORE_VERSION}:${clean(person, "anon")}`;
}

export function readJSON(storage, key) {
  try {
    const raw = storage.getItem(key);
    return raw == null ? null : JSON.parse(raw);
  } catch {
    return null;
  }
}

export function writeJSON(storage, key, value) {
  try {
    storage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

export function removeKey(storage, key) {
  try {
    storage.removeItem(key);
  } catch {
    /* storage blocked: nothing to remove */
  }
}

/** Save only the grid fields of each window. */
export function saveLayout(storage, key, items) {
  return writeJSON(storage, key, items.map(({ id, x, y, w, h }) => ({ id, x, y, w, h })));
}

export function loadLayout(storage, key) {
  const v = readJSON(storage, key);
  return Array.isArray(v) ? v : null;
}

export function clearLayout(storage, key) {
  removeKey(storage, key);
}
