import test from "node:test";
import assert from "node:assert/strict";
import { applyPrefs, watchDevice } from "../src/js/prefs.js";
import { createMessages, dirFor, format, EN } from "../src/js/i18n.js";

/** Run with a device that asks for these, and for nothing else. */
function onDevice(asked, run) {
  const before = globalThis.matchMedia, listeners = [];
  globalThis.matchMedia = (query) => ({ matches: asked.some((word) => query.includes(word)), addEventListener: (_, fn) => listeners.push(fn), removeEventListener: (_, fn) => listeners.splice(listeners.indexOf(fn), 1) });
  try { return run(listeners); } finally { globalThis.matchMedia = before; }
}
function page() {
  const attrs = {}, events = [];
  return { attrs, events, root: {
    setAttribute: (k, v) => { attrs[k] = v; }, removeAttribute: (k) => { delete attrs[k]; },
    toggleAttribute: (k, on) => { if (on) attrs[k] = ""; else delete attrs[k]; },
    ownerDocument: { dispatchEvent: (e) => events.push(e.type) }
  } };
}

test("the page follows the device's settings and the language, and tells the kit's scripts", () => {
  const { attrs, events, root } = page();
  onDevice(["reduced-motion", "contrast"], () => applyPrefs("ar", root));
  assert.deepEqual(attrs, { "data-k-calm": "", "data-k-motion": "reduce", lang: "ar", dir: "rtl" });
  onDevice([], () => applyPrefs("en", root));
  assert.deepEqual(attrs, { lang: "en", dir: "ltr" });
  assert.deepEqual(events, ["k:prefs", "k:prefs"]);
});

test("a change on the device is heard until the kit stops", () => {
  let heard = 0;
  onDevice([], (listeners) => {
    const stop = watchDevice(() => heard++);
    assert.equal(listeners.length, 2);
    listeners[0]();
    stop();
    assert.equal(listeners.length, 0);
  });
  assert.equal(heard, 1);
});

test("the kit's words: the app's own, else the kit's; right-to-left languages are known", () => {
  const t = createMessages({ "menu.open": "Ouvrir {title}" });
  assert.equal(t("menu.open", { title: "Argent" }), "Ouvrir Argent");
  assert.equal(t("window.more", { title: "Money" }), "More about Money", "falls back to the kit's word");
  assert.equal(t("no.such.key"), "no.such.key");
  assert.equal(format("{a} and {b}", { a: 1 }), "1 and {b}");
  for (const l of ["he", "he-IL", "ar", "fa", "ur", "yi"]) assert.equal(dirFor(l), "rtl", l);
  for (const l of ["en", "pt-BR", "es", "hi", undefined]) assert.equal(dirFor(l), "ltr", String(l));
  for (const v of Object.values(EN)) assert.ok(!/[\u2013\u2014]/.test(v));
});
