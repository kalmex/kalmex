import test from "node:test";
import assert from "node:assert/strict";
import {
  memoryStorage, layoutKey, prefsKey, saveLayout, loadLayout, clearLayout, readJSON, writeJSON
} from "../src/js/store.js";
import { normalizePrefs, effectivePrefs, loadPrefs, savePrefs, applyPrefs, DEFAULT_PREFS } from "../src/js/prefs.js";
import { createMessages, dirFor, format, formatNumber, EN } from "../src/js/i18n.js";

test("layouts are saved per person and per screen", () => {
  const s = memoryStorage();
  const a = layoutKey({ screen: "home", person: "noa" });
  const b = layoutKey({ screen: "home", person: "dana" });
  const c = layoutKey({ screen: "money", person: "noa" });
  assert.equal(new Set([a, b, c]).size, 3);
  saveLayout(s, a, [{ id: "money", x: 1, y: 2, w: 3, h: 4, extra: "dropped" }]);
  assert.deepEqual(loadLayout(s, a), [{ id: "money", x: 1, y: 2, w: 3, h: 4 }]);
  assert.equal(loadLayout(s, b), null, "another person starts from the default");
  clearLayout(s, a);
  assert.equal(loadLayout(s, a), null, "reset forgets the saved layout");
});

test("keys are safe even with odd ids", () => {
  assert.equal(layoutKey({ screen: "home page", person: "r@x.example" }), "kalmex:layout:v1:home_page:r@x.example");
  assert.equal(prefsKey(), "kalmex:prefs:v1:anon");
});

test("broken or blocked storage never breaks the screen", () => {
  const s = memoryStorage();
  s.setItem("k", "{not json");
  assert.equal(readJSON(s, "k"), null);
  const blocked = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); }, removeItem() { throw new Error("blocked"); } };
  assert.equal(readJSON(blocked, "k"), null);
  assert.equal(writeJSON(blocked, "k", 1), false);
  assert.doesNotThrow(() => clearLayout(blocked, "k"));
  assert.equal(loadLayout(blocked, "k"), null);
});

test("settings are cleaned: text size 100% to 200%, known modes only", () => {
  assert.deepEqual(normalizePrefs({}), { ...DEFAULT_PREFS });
  assert.equal(normalizePrefs({ textScale: 5 }).textScale, 2);
  assert.equal(normalizePrefs({ textScale: 0.2 }).textScale, 1);
  assert.equal(normalizePrefs({ textScale: "x" }).textScale, 1);
  assert.equal(normalizePrefs({ calm: true }).calm, "on");
  assert.equal(normalizePrefs({ calm: "loud" }).calm, "system");
  assert.equal(normalizePrefs({ motion: "reduce" }).motion, "reduce");
  assert.equal(normalizePrefs({ lang: "he-IL" }).lang, "he-IL");
  assert.equal(normalizePrefs({ lang: "<script>" }).lang, "en");
  assert.equal(normalizePrefs(null).captions, true);
});

test("system settings are followed unless the person chose", () => {
  const dev = { reduceMotion: true, moreContrast: true };
  const e = effectivePrefs({}, dev);
  assert.equal(e.reduceMotion, true);
  assert.equal(e.calm, true);
  const own = effectivePrefs({ motion: "full", calm: "off" }, dev);
  assert.equal(own.reduceMotion, false);
  assert.equal(own.calm, false);
  assert.equal(effectivePrefs({ motion: "reduce" }, {}).reduceMotion, true);
  assert.equal(effectivePrefs({ lang: "he" }, {}).dir, "rtl");
  assert.equal(effectivePrefs({ lang: "he", dir: "ltr" }, {}).dir, "ltr");
});

test("settings are saved per person", () => {
  const s = memoryStorage();
  savePrefs(s, "noa", { textScale: 2, calm: "on" });
  assert.equal(loadPrefs(s, "noa").textScale, 2);
  assert.equal(loadPrefs(s, "dana").textScale, 1);
});

test("applying settings marks the page root", () => {
  const attrs = {}, props = {};
  const root = {
    setAttribute: (k, v) => { attrs[k] = v; }, removeAttribute: (k) => { delete attrs[k]; },
    style: { setProperty: (k, v) => { props[k] = v; } }, ownerDocument: null
  };
  applyPrefs({ textScale: 2, calm: "on", motion: "reduce", captions: false, lang: "ar" }, { root, device: {} });
  assert.deepEqual(attrs, { "data-k-calm": "", "data-k-motion": "reduce", "data-k-captions": "off", lang: "ar", dir: "rtl" });
  assert.equal(props["--k-text-scale"], "2");
  applyPrefs({}, { root, device: {} });
  assert.equal(attrs["data-k-calm"], undefined);
  assert.equal(attrs["data-k-motion"], undefined);
  assert.equal(attrs.dir, "ltr");
});

test("language ready: messages, fallbacks, direction, numbers", () => {
  const t = createMessages({ "window.open": "Ouvrir {center}" });
  assert.equal(t("window.open", { center: "Argent" }), "Ouvrir Argent");
  assert.equal(t("window.more", { title: "Money" }), "More about Money", "falls back to English");
  assert.equal(t("no.such.key"), "no.such.key");
  assert.equal(format("{a} and {b}", { a: 1 }), "1 and {b}");
  for (const l of ["he", "he-IL", "ar", "fa", "ur", "yi"]) assert.equal(dirFor(l), "rtl", l);
  for (const l of ["en", "pt-BR", "es", "hi", undefined]) assert.equal(dirFor(l), "ltr", String(l));
  assert.equal(formatNumber(48200, "en"), "48,200");
  assert.equal(formatNumber(48200.5, "de"), "48.200,5");
  for (const v of Object.values(EN)) assert.ok(!/[\u2013\u2014]/.test(v));
});
