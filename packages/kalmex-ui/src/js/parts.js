// Builders for the kit's parts, so plain-script screens never hand-write part markup.
// The React components (src/react) render exactly the same markup.

import { createMessages } from "./i18n.js";
import { icon } from "./icons.js";

const defaultT = createMessages();

function el(tag, attrs = {}, children = []) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else n.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of [].concat(children)) if (c != null) n.append(c);
  return n;
}

function iconNode(name) {
  const t = document.createElement("template");
  t.innerHTML = icon(name);
  return t.content.firstChild;
}

/** Safe id part from any string. */
export const idPart = (s) => String(s).toLowerCase().replace(/[^a-z0-9_-]+/g, "-");

/**
 * A glass window with a title bar (dot, title, More, Open) and a body that scrolls inside.
 * spec: { id, title, center, tone: "cyan" | "gold", more, html (trusted markup) or content (Node),
 *         movable (true inside the window grid), corners (default true), back (a function: a Back arrow
 *         at the start of the bar returns to the window this one was opened from) }
 */
export function buildWindow(spec, { t = defaultT } = {}) {
  const id = idPart(spec.id);
  const titleId = `k-win-${id}-title`, moreId = `k-win-${id}-more`;
  const gold = spec.tone === "gold";
  const cls = ["k", "k-win"];
  if (gold) cls.push("k-tone-gold");
  if (spec.corners === false) cls.push("k-win--plain");
  const win = el("section", { class: cls.join(" "), "data-k-id": spec.id, ...(spec.center ? { "data-k-opens": "true" } : {}), "aria-labelledby": titleId });
  const label = el("span", { class: "k-label", id: titleId, text: spec.title });
  const dot = el("i", { class: "k-dot", "aria-hidden": "true" });
  const handle = spec.movable === false
    ? el("div", { class: "k-win__handle" }, [dot, label])
    : el("button", { type: "button", class: "k-win__handle", "aria-pressed": "false" }, [dot, label]);
  const bar = el("div", { class: "k-win__bar" }, [handle]);
  if (typeof spec.back === "function") {
    const back = el("button", { type: "button", class: "k k-ibtn", "data-k-back": true, "aria-label": t("window.back") },
      [el("span", { class: "k-in" }, [iconNode("back")])]);
    back.addEventListener("click", spec.back);
    bar.prepend(back);
  }
  if (spec.more) {
    bar.append(el("button", {
      type: "button", class: "k k-ibtn", "data-k-more": true, "aria-expanded": "false",
      "aria-controls": moreId, "aria-label": t("window.more", { title: spec.title })
    }, [el("span", { class: "k-in" }, [iconNode("more")])]));
  }
  if (spec.center) {
    bar.append(el("button", {
      type: "button", class: "k k-ibtn", "data-k-open": true,
      "aria-label": t("window.open", { center: spec.center })
    }, [el("span", { class: "k-in" }, [iconNode("open")])]));
  }
  const body = el("div", { class: "k-win__body", tabindex: "0" });
  if (spec.content) body.append(spec.content);
  else if (spec.html) body.innerHTML = spec.html;
  if (spec.more) body.append(el("p", { class: "k-win__more", id: moreId, hidden: true, text: spec.more }));
  win.append(el("div", { class: "k-in" }, [bar, body]));
  if (spec.movable !== false) win.append(el("div", { class: "k-win__grip", "aria-hidden": "true" }));
  return win;
}

/**
 * A compact menu: one row per place, a small icon and the name. spec: { label, items: [{ icon, name,
 * note, pressed, tone: "bad", onClick }] }. A row without onClick only shows.
 */
export function buildMenu(spec) {
  const list = el("ul", { class: "k-menu", role: "list", "aria-label": spec.label });
  for (const it of spec.items || []) {
    const cls = "k-menu__item" + (it.tone === "bad" ? " k-menu__item--bad" : "");
    const parts = [
      el("span", { class: "k-menu__icon", "aria-hidden": "true" }, it.icon ? [iconNode(it.icon)] : []),
      el("span", { class: "k-menu__name", text: it.name })
    ];
    if (it.note) parts.push(el("span", { class: "k-menu__note", text: it.note }));
    let row;
    if (it.onClick) {
      row = el("button", { type: "button", class: cls, ...(it.pressed ? { "aria-current": "true" } : {}) }, parts);
      row.addEventListener("click", it.onClick);
    } else row = el("div", { class: cls }, parts);
    list.append(el("li", {}, [row]));
  }
  return list;
}

/** A panel: a glass window without a title bar. */
export function buildPanel(content, { tone } = {}) {
  const p = el("div", { class: "k k-panel" + (tone === "gold" ? " k-tone-gold" : "") });
  const inner = el("div", { class: "k-in" });
  if (content) inner.append(content);
  p.append(inner);
  return p;
}

/**
 * A button. variant: "main" (the one gold action per screen) | "secondary" | "ghost".
 * pressed: true/false makes it a toggle (aria-pressed); icon: an icon name shown after the words.
 */
export function buildButton({ label, variant = "secondary", icon: ic, pressed, type = "button", onClick } = {}) {
  const cls = ["k", "k-btn"];
  if (variant === "main") cls.push("k-btn--main");
  if (variant === "ghost") cls.push("k-btn--ghost");
  const inner = el("span", { class: "k-in" }, [document.createTextNode(label)]);
  if (ic) inner.append(iconNode(ic));
  const b = el("button", { type, class: cls.join(" "), "aria-pressed": pressed == null ? null : String(!!pressed) }, [inner]);
  if (onClick) b.addEventListener("click", onClick);
  return b;
}

/** A small round icon button. label is required: it is what screen readers say. */
export function buildIconButton({ label, icon: ic, onClick } = {}) {
  if (!label) throw new Error("Kalmex icon buttons need a label");
  const b = el("button", { type: "button", class: "k k-ibtn", "aria-label": label }, [el("span", { class: "k-in" }, [iconNode(ic)])]);
  if (onClick) b.addEventListener("click", onClick);
  return b;
}

export const CHIP_STATES = ["info", "needs", "done", "failed", "paused"];

/** A state chip: a neutral tag with a small colored dot. */
export function buildChip({ text, state = "info" } = {}) {
  const s = CHIP_STATES.includes(state) ? state : "info";
  return el("span", { class: "k-chip" + (s === "info" ? "" : ` k-chip--${s}`), text });
}

/** A text field in a glass frame. label is required (screen readers); placeholder is optional. */
export function buildField({ label, placeholder = "", name, type = "text", value = "" } = {}) {
  if (!label) throw new Error("Kalmex fields need a label");
  const input = el("input", { type, name, placeholder, "aria-label": label });
  input.value = value;
  return el("label", { class: "k k-field" }, [el("span", { class: "k-in" }, [input])]);
}
