// The snap-grid window manager: drag a title bar, pull the lower corner, everything snaps to the grid
// and makes room (auto-arrange); the layout is saved per person and screen; one reset; on a phone
// the windows stack in one column. Full keyboard use: focus a title, Enter, arrows (Shift resizes),
// Enter drops, Escape puts it back. Every window opens its own center.

import {
  copyLayout, settle, place, moveBy, resizeBy, toRect, gridHeight, fromPointer, restoreLayout,
  readingOrder, sameLayout
} from "./grid.js";
import { defaultStorage, layoutKey, loadLayout, saveLayout, clearLayout } from "./store.js";
import { readFrom, DECK_SCHEMA, isRtl } from "./settings.js";
import { createMessages } from "./i18n.js";
import { fire } from "./lights.js";

let deckCount = 0;

/**
 * container: the element holding the windows (each a .k-win with data-k-id).
 * options:
 *   layout: [{ id, x, y, w, h }] default layout (columns from the start side, rows from the top)
 *   screen, person: which saved layout to use
 *   storage: where layouts are saved (browser storage by default)
 *   t: messages (i18n createMessages), announce(text): optional extra announcer
 *   onOpen(id, windowEl): open the window's center; onChange(layout); onSaved(layout); onReset(layout)
 *   clicks: false when the windows handle More and Open themselves (the React components do)
 */
export function createDeck(container, options = {}) {
  const o = { screen: "home", person: "anon", t: createMessages(), ...options };
  const t = o.t;
  const storage = o.storage || defaultStorage();
  const key = layoutKey({ screen: o.screen, person: o.person });
  const uid = `k-deck-${++deckCount}`;
  container.classList.add("k-deck");

  const ghost = document.createElement("div");
  ghost.className = "k-deck__ghost";
  ghost.setAttribute("aria-hidden", "true");
  const live = document.createElement("div");
  live.className = "k-sr";
  live.setAttribute("aria-live", "polite");
  const help = document.createElement("p");
  help.className = "k-sr";
  help.id = `${uid}-help`;
  help.textContent = t("deck.help");
  container.prepend(help, live);
  container.append(ghost);

  const defaults = copyLayout(o.layout || []);
  let m = metrics();
  let items = restoreLayout(loadLayout(storage, key), defaults, m);
  let stacked = false;
  let drag = null;   // pointer drag
  let grab = null;   // keyboard move: { id, snapshot }

  function metrics() {
    const s = readFrom(container, DECK_SCHEMA);
    return { ...s, width: container.clientWidth };
  }
  const wins = () => [...container.querySelectorAll(":scope > .k-win[data-k-id]")];
  const winById = (id) => container.querySelector(`:scope > .k-win[data-k-id="${CSS.escape(id)}"]`);
  const itemById = (id) => items.find((q) => q.id === id);
  const titleOf = (id) => {
    const w = winById(id);
    const l = w && w.querySelector(".k-win__bar .k-label");
    return l ? l.textContent : id;
  };
  const say = (text) => {
    live.textContent = "";
    setTimeout(() => { live.textContent = text; }, 30);
    if (o.announce) o.announce(text);
  };

  function wire() {
    for (const w of wins()) {
      const h = w.querySelector(".k-win__handle");
      if (h && h.tagName === "BUTTON") h.setAttribute("aria-describedby", help.id);
    }
  }

  function orderDom() {
    const order = readingOrder(items);
    const now = wins().map((w) => w.dataset.kId);
    if (order.length === now.length && order.every((id, i) => id === now[i])) return;
    const active = document.activeElement;
    for (const id of order) {
      const w = winById(id);
      if (w) container.insertBefore(w, ghost);
    }
    if (active && container.contains(active) && document.activeElement !== active) active.focus({ preventScroll: true });
  }

  function layout() {
    m = metrics();
    const rtl = isRtl(container);
    stacked = m.width < m.stackBelow;
    container.classList.toggle("is-stacked", stacked);
    orderDom();
    for (const w of wins()) {
      const h = w.querySelector(".k-win__handle");
      if (h && h.tagName === "BUTTON") h.tabIndex = stacked ? -1 : 0;
    }
    if (stacked) {
      for (const w of wins()) w.style.left = w.style.top = w.style.width = w.style.height = "";
      container.style.height = "";
      return;
    }
    for (const it of items) {
      const w = winById(it.id);
      if (!w) continue;
      w.classList.toggle("is-single-row", it.h === 1);
      if (w.classList.contains("is-moving")) continue;
      const r = toRect(it, m, rtl);
      w.style.left = r.left + "px";
      w.style.top = r.top + "px";
      w.style.width = r.width + "px";
      w.style.height = r.height + "px";
    }
    container.style.height = gridHeight(items, m) + "px";
  }

  function showGhost(it) {
    if (!it) { ghost.classList.remove("is-on"); return; }
    const r = toRect(it, m, isRtl(container));
    Object.assign(ghost.style, { left: r.left + "px", top: r.top + "px", width: r.width + "px", height: r.height + "px" });
    ghost.classList.add("is-on");
  }

  function commit(silent) {
    saveLayout(storage, key, items);
    if (o.onChange) o.onChange(copyLayout(items));
    if (!silent && o.onSaved) o.onSaved(copyLayout(items));
  }

  /* ---------- pointer: drag the title bar, pull the lower corner ---------- */
  function onDown(e) {
    if (stacked || grab || e.button > 0) return;
    const w = e.target.closest(".k-win");
    if (!w || w.parentElement !== container) return;
    const grip = e.target.closest(".k-win__grip");
    const bar = e.target.closest(".k-win__bar");
    if (!grip && (!bar || e.target.closest(".k-ibtn, a, input, select, textarea"))) return;
    const it = itemById(w.dataset.kId);
    if (!it) return;
    drag = {
      it: { ...it }, start: { ...it }, w, mode: grip ? "size" : "move", sx: e.clientX, sy: e.clientY,
      px: w.offsetLeft, py: w.offsetTop, pw: w.offsetWidth, ph: w.offsetHeight, rtl: isRtl(container), id: e.pointerId
    };
    w.classList.add("is-moving");
    try { w.setPointerCapture(e.pointerId); } catch { /* old browsers */ }
    e.preventDefault();
  }
  function onMove(e) {
    if (!drag || e.pointerId !== drag.id) return;
    const dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
    const dxl = drag.rtl ? -dx : dx;
    const cw = (m.width - m.gap * (m.cols - 1)) / m.cols;
    if (drag.mode === "move") {
      drag.w.style.left = drag.px + dx + "px";
      drag.w.style.top = drag.py + dy + "px";
    } else {
      const width = Math.max(cw * m.minW, drag.pw + dxl);
      drag.w.style.width = width + "px";
      if (drag.rtl) drag.w.style.left = drag.px + drag.pw - width + "px";
      drag.w.style.height = Math.max(m.row, drag.ph + dy) + "px";
    }
    drag.it = fromPointer(drag.start, drag.mode, dxl, dy, m, m);
    // the ghost shows where the window will really land (after auto-arrange), the same place a reload shows
    const landed = place(items, drag.it, m).find((q) => q.id === drag.it.id);
    showGhost(landed);
  }
  function onUp(e) {
    if (!drag || (e && e.pointerId !== drag.id)) return;
    const d = drag;
    drag = null;
    d.w.classList.remove("is-moving");
    showGhost(null);
    const before = copyLayout(items);
    items = place(items, d.it, m);
    layout();
    if (!sameLayout(before, items)) {
      commit(false);
      say(t("deck.dropped", { title: titleOf(d.it.id) }));
    }
  }

  /* ---------- keyboard ---------- */
  function position(id) {
    const it = itemById(id);
    return { title: titleOf(id), col: it.x + 1, row: it.y + 1, w: it.w, h: it.h };
  }
  function startGrab(id, handle) {
    grab = { id, snapshot: copyLayout(items), handle };
    handle.setAttribute("aria-pressed", "true");
    winById(id).classList.add("is-grabbed");
    showGhost(itemById(id));
    say(t("deck.grabbed", position(id)));
  }
  function endGrab(keep) {
    if (!grab) return;
    const g = grab;
    grab = null;
    g.handle.setAttribute("aria-pressed", "false");
    const w = winById(g.id);
    if (w) w.classList.remove("is-grabbed");
    showGhost(null);
    if (!keep) {
      items = g.snapshot;
      layout();
      say(t("deck.cancelled", { title: titleOf(g.id) }));
      return;
    }
    if (!sameLayout(g.snapshot, items)) commit(false);
    say(t("deck.dropped", { title: titleOf(g.id) }));
  }
  function nudge(dx, dy, resize) {
    const id = grab.id;
    items = resize ? resizeBy(items, id, dx, dy, m) : moveBy(items, id, dx, dy, m);
    layout();
    showGhost(itemById(id));
    say(t(resize ? "deck.resized" : "deck.moved", position(id)));
  }
  function onKey(e) {
    const handle = e.target.closest(".k-win__handle");
    if (handle && handle.tagName === "BUTTON" && !stacked) {
      const w = handle.closest(".k-win");
      const id = w && w.dataset.kId;
      const enter = e.key === "Enter" || e.key === " " || e.key === "Spacebar";
      if (!grab && enter) { e.preventDefault(); startGrab(id, handle); return; }
      if (grab && grab.id === id) {
        const rtl = isRtl(container);
        const map = { ArrowLeft: [rtl ? 1 : -1, 0], ArrowRight: [rtl ? -1 : 1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
        if (map[e.key]) { e.preventDefault(); nudge(map[e.key][0], map[e.key][1], e.shiftKey); return; }
        if (enter) { e.preventDefault(); endGrab(true); return; }
        if (e.key === "Escape") { e.preventDefault(); endGrab(false); return; }
      }
      return;
    }
    const body = e.target.classList && e.target.classList.contains("k-win__body") ? e.target : null;
    if (body && o.clicks !== false && (e.key === "Enter" || e.key === " ")) {
      e.preventDefault();
      open(body.closest(".k-win"));
    }
  }
  function onFocusOut(e) {
    if (!grab || e.target !== grab.handle) return;
    // moving a window in the page order can blur its title for a moment; only a real focus move drops it
    setTimeout(() => { if (grab && document.activeElement !== grab.handle) endGrab(true); }, 0);
  }

  /* ---------- clicks: More, Open, the body opens the center ---------- */
  function open(w) {
    if (!w) return;
    const id = w.dataset.kId;
    fire(w, () => { if (o.onOpen) o.onOpen(id, w); });
  }
  function onClick(e) {
    const w = e.target.closest(".k-win");
    if (!w || w.parentElement !== container) return;
    const more = e.target.closest("[data-k-more]");
    if (more) {
      const box = w.querySelector(".k-win__more");
      if (box) {
        box.hidden = !box.hidden;
        more.setAttribute("aria-expanded", String(!box.hidden));
      }
      return;
    }
    if (e.target.closest("[data-k-open]")) { open(w); return; }
    const body = e.target.closest(".k-win__body");
    if (body && !e.target.closest("a, button, input, select, textarea, label, [data-k-no-open]")) open(w);
  }

  container.addEventListener("pointerdown", onDown);
  container.addEventListener("pointermove", onMove);
  container.addEventListener("pointerup", onUp);
  container.addEventListener("pointercancel", onUp);
  if (o.clicks !== false) container.addEventListener("click", onClick);
  container.addEventListener("keydown", onKey);
  container.addEventListener("focusout", onFocusOut);
  const ro = typeof ResizeObserver === "function" ? new ResizeObserver(() => { if (!drag) layout(); }) : null;
  if (ro) ro.observe(container);
  const onPrefs = () => layout();
  document.addEventListener("k:prefs", onPrefs);

  items = settle(items);
  wire();
  layout();

  return {
    /** The current layout (a copy). */
    get layout() { return copyLayout(items); },
    get stacked() { return stacked; },
    /** Back to the default layout; forgets the saved one. */
    reset() {
      if (grab) endGrab(false);
      items = settle(copyLayout(defaults));
      clearLayout(storage, key);
      layout();
      say(t("deck.reset"));
      if (o.onChange) o.onChange(copyLayout(items));
      if (o.onReset) o.onReset(copyLayout(items));
    },
    /** Set a layout from code (it is auto-arranged and saved). */
    setLayout(next) {
      items = restoreLayout(next, defaults, m);
      layout();
      commit(true);
    },
    /** Re-measure (after windows were added or text size changed). */
    refresh() { wire(); layout(); },
    open(id) { open(winById(id)); },
    destroy() {
      container.removeEventListener("pointerdown", onDown);
      container.removeEventListener("pointermove", onMove);
      container.removeEventListener("pointerup", onUp);
      container.removeEventListener("pointercancel", onUp);
      container.removeEventListener("click", onClick);
      container.removeEventListener("keydown", onKey);
      container.removeEventListener("focusout", onFocusOut);
      document.removeEventListener("k:prefs", onPrefs);
      if (ro) ro.disconnect();
      ghost.remove(); live.remove(); help.remove();
      container.classList.remove("k-deck", "is-stacked");
    }
  };
}
