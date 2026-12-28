// Toast (short notices) and captions (everything Kalmex says, written on screen).

import { motionSettings } from "./lights.js";
import { createMessages } from "./i18n.js";

function framedBox(className, attrs) {
  const box = document.createElement("div");
  box.className = `k ${className}`;
  for (const [k, v] of Object.entries(attrs)) box.setAttribute(k, v);
  // a notice layer of the page (the toast, the captions): the kit's own frame over the page, there before anyone acts
  // (S28 - CHAT-EXCHANGE-WINDOW fix 2: the chat's browser test reads this mark, never the class)
  box.setAttribute("data-k-overlay", "notice");
  const inner = document.createElement("div");
  inner.className = "k-in";
  inner.setAttribute("data-k-overlay", "notice");
  box.append(inner);
  return { box, inner };
}

/**
 * A toast. Returns { show(text, ms), el }. It stands at the bottom of the screen, over the page; a screen whose words or
 * buttons are there gives it a place of its own: an empty element with data-k-notice-place. The newest place wins (an
 * open dialog brings one), and there the toast takes room of its own while it shows, so it lies over nothing.
 */
export function createToast({ parent = document.body, t = createMessages() } = {}) {
  const { box, inner } = framedBox("k-toast", { role: "status", "aria-live": "polite", "aria-label": t("toast.region") });
  parent.append(box);
  let timer = 0;
  return {
    el: box,
    show(text, ms) {
      const place = [...document.querySelectorAll("[data-k-notice-place]")].at(-1) || parent;
      if (box.parentNode !== place) place.append(box);
      inner.textContent = text;
      box.classList.add("is-on");
      clearTimeout(timer);
      timer = setTimeout(() => box.classList.remove("is-on"), ms || motionSettings().toastMs || 2300);
    },
    hide() { clearTimeout(timer); box.classList.remove("is-on"); },
    destroy() { clearTimeout(timer); box.remove(); }
  };
}

/**
 * Captions for everything Kalmex says. say(text) shows the words on screen (and reads them to
 * screen readers unless live is false, for when the voice is already audible).
 */
export function createCaptions({ parent = document.body, t = createMessages(), live = true, keep = 2 } = {}) {
  const { box, inner } = framedBox("k-captions", { role: "log", "aria-live": live ? "polite" : "off", "aria-label": t("captions.region") });
  const who = document.createElement("span");
  who.className = "k-label";
  who.textContent = t("captions.speaker");
  inner.append(who);
  parent.append(box);
  let timer = 0;
  return {
    el: box,
    say(text, { speaker, ms } = {}) {
      if (speaker) who.textContent = speaker;
      const line = document.createElement("p");
      line.className = "k-captions__line";
      line.textContent = text;
      inner.append(line);
      const lines = inner.querySelectorAll(".k-captions__line");
      for (let i = 0; i < lines.length - keep; i++) lines[i].remove();
      box.classList.add("is-on");
      clearTimeout(timer);
      const dwell = ms || Math.max(motionSettings().captionMs || 6000, text.split(/\s+/).length * 420);
      timer = setTimeout(() => box.classList.remove("is-on"), dwell);
    },
    clear() { clearTimeout(timer); box.classList.remove("is-on"); inner.querySelectorAll(".k-captions__line").forEach((n) => n.remove()); },
    destroy() { clearTimeout(timer); box.remove(); }
  };
}
