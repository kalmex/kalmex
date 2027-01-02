// The toast: a short notice.

import { motionSettings } from "./lights.js";
import { createMessages } from "./i18n.js";

/**
 * A toast. Returns { show(text, ms), el }. It stands at the bottom of the screen, over the page; a screen whose words or
 * buttons are there gives it a place of its own: an empty element with data-k-notice-place. The newest place wins (an
 * open dialog brings one), and there the toast takes room of its own while it shows, so it lies over nothing.
 */
export function createToast({ parent = document.body, t = createMessages() } = {}) {
  const box = document.createElement("div"), inner = document.createElement("div");
  box.className = "k k-toast";
  inner.className = "k-in";
  box.setAttribute("role", "status");
  box.setAttribute("aria-live", "polite");
  box.setAttribute("aria-label", t("toast.region"));
  // the kit's own frame over the page, there before anyone acts (the chat's browser test reads this mark, never the class)
  for (const part of [box, inner]) part.setAttribute("data-k-overlay", "notice");
  box.append(inner);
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
