// The demo only composes kit parts and calls kit functions; it never sets colors or styles.
(function () {
  "use strict";
  const K = window.KalmexUI;
  let stop = K.mountKit();
  K.createWaves(document.getElementById("waves"));
  const toast = K.createToast();

  const more = document.querySelector("[data-k-more]");
  more.addEventListener("click", () => K.fire(more, () => {
    const open = more.getAttribute("aria-expanded") !== "true";
    more.setAttribute("aria-expanded", String(open));
    document.getElementById(more.getAttribute("aria-controls")).hidden = !open;
  }));
  for (const button of document.querySelectorAll("[data-notice]")) {
    button.addEventListener("click", () => K.fire(button, () => toast.show(button.dataset.notice)));
  }
  const direction = document.getElementById("direction");
  direction.addEventListener("click", () => K.fire(direction, () => {
    const mirrored = direction.getAttribute("aria-pressed") !== "true";
    direction.setAttribute("aria-pressed", String(mirrored));
    stop();
    stop = K.mountKit(mirrored ? "ar" : "en");
  }));
})();
