// The kit's test screen: 7 windows on the snap grid plus every part from the reference page.
// It only composes kit parts and calls kit functions; it never sets colors or styles.
(function () {
  "use strict";
  const K = window.KalmexUI;
  const $ = (s) => document.querySelector(s);
  const PERSON = "demo";

  const kit = K.mountKit({ person: PERSON, background: $("#waves") });
  const toast = K.createToast();
  const captions = K.createCaptions();

  /* ---------- the 7 windows ---------- */
  const WINDOWS = [
    { id: "money", title: "Money", center: "Money center", x: 0, y: 0, w: 5, h: 2,
      html: '<div class="k-num">48,200<small>cash</small></div><canvas class="k-spark" role="img" aria-label="Cash over the last 14 weeks, rising"></canvas>',
      more: "Up 12% on last month. Runway 7.5 months. 1 failed payment: A. Levi, 640." },
    { id: "needs", title: "Needs you", center: "Action center", tone: "gold", x: 5, y: 0, w: 4, h: 2,
      html: '<div class="k-row"><b>3 reply drafts</b><span class="k-meta">2 min</span></div><div class="k-row"><b>Dan owes 4,500</b><span class="k-meta">chase?</span></div>',
      more: "Drafts are in your voice, written from your sent mail. Edit any before it goes." },
    { id: "leads", title: "Leads", center: "Leads center", x: 9, y: 0, w: 3, h: 2,
      html: '<div class="k-num">7<small>new</small></div><div class="k-row"><span class="k-chip k-chip--failed">2 waiting 1h+</span></div>',
      more: "Instagram 4, website 3. Answered within 10 minutes, leads close 3 times as often." },
    { id: "today", title: "Today", center: "Calendar", x: 0, y: 2, w: 5, h: 4,
      html: '<div class="k-row"><span class="k-meta k-meta--start">11:00</span><b>Club manager</b><span class="k-chip k-chip--needs k-push">Prep ready</span></div>' +
        '<div class="k-row"><span class="k-meta k-meta--start">14:00</span><b>Supplier call</b></div>' +
        '<div class="k-row"><span class="k-meta k-meta--start">17:30</span><b>Lesson block</b></div>',
      more: "Focus 9:00-11:00 is protected. The supplier asked to move to 15:00." },
    { id: "insight", title: "Insight", center: "Insights", x: 5, y: 2, w: 7, h: 2,
      html: '<div class="k-row"><b>Before/after posts with a price brought all 4 paying customers this month. Reels brought followers, no buyers.</b></div>',
      more: "Suggestion: 2 before/after posts a week with a booking link. Result report in 3 weeks." },
    { id: "loops", title: "Loops", center: "Loops center", x: 5, y: 4, w: 4, h: 2,
      html: '<div class="k-num">14<small>running</small></div><div class="k-row"><span class="k-up">+3,240 this month</span><span class="k-chip k-chip--needs k-push">1 needs you</span></div>',
      more: "Payment failed, chase it: 2 recovered. Competitor check found nothing 5 runs." },
    { id: "inbox", title: "Inbox", center: "Inbox center", x: 9, y: 4, w: 3, h: 2,
      html: '<div class="k-num">12<small>new</small></div><div class="k-row"><b>3 need a reply</b><span class="k-meta">drafts ready</span></div>',
      more: "Replies are drafted in your voice inside each thread. Nothing is sent without you." }
  ];

  const deckEl = $("#deck");
  for (const w of WINDOWS) deckEl.append(K.buildWindow(w));
  const deck = K.createDeck(deckEl, {
    screen: "home",
    person: PERSON,
    layout: WINDOWS.map(({ id, x, y, w, h }) => ({ id, x, y, w, h })),
    onOpen: (id) => { location.hash = "center=" + id; },
    onSaved: () => toast.show("Layout saved"),
    onReset: () => toast.show("Back to the default layout")
  });
  $("#reset").addEventListener("click", (e) => { K.fire(e.currentTarget); deck.reset(); });
  K.watchSpark(deckEl.querySelector(".k-spark"), [31, 33, 32, 35, 34, 37, 39, 38, 41, 43, 42, 45, 46, 48.2]);

  /* ---------- centers: every window opens its own ---------- */
  let lastOpen = null;
  function route() {
    const m = /^#center=([\w-]+)$/.exec(location.hash);
    const spec = m && WINDOWS.find((w) => w.id === m[1]);
    $("#home").hidden = !!spec;
    $("#center").hidden = !spec;
    if (spec) {
      lastOpen = spec.id;
      $("#center-title").textContent = spec.center;
      const body = $("#center-body");
      body.innerHTML = spec.html;
      const p = document.createElement("p");
      p.className = "k-text";
      p.textContent = spec.more;
      body.append(p);
      body.querySelectorAll(".k-spark").forEach((c) => c.remove());
      scrollTo(0, 0);
      $("#center-title").focus();
    } else if (lastOpen) {
      deck.refresh();
      const back = deckEl.querySelector(`[data-k-id="${lastOpen}"] [data-k-open]`);
      if (back) back.focus();
      lastOpen = null;
    }
  }
  addEventListener("hashchange", route);
  $("#back").addEventListener("click", () => { location.hash = ""; });
  route();

  /* ---------- parts ---------- */
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-demo]");
    if (b) K.fire(b, () => toast.show(b.dataset.demo));
  });
  $("#talk").addEventListener("click", (e) => {
    K.fire(e.currentTarget, () => {
      toast.show("Listening");
      captions.say("I'm listening. Ask me anything about the business.");
    });
  });

  /* ---------- access settings (saved per person) ---------- */
  function syncAccess() {
    const p = kit.prefs;
    const e = K.effectivePrefs(p, K.readDevice());
    document.querySelectorAll("[data-scale]").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.scale) === p.textScale)));
    const set = (k, v) => { const b = document.querySelector(`[data-pref="${k}"]`); if (b) b.setAttribute("aria-pressed", String(v)); };
    set("calm", e.calm);
    set("motion", e.reduceMotion);
    set("captions", e.captions);
    set("rtl", e.dir === "rtl");
  }
  document.addEventListener("click", (e) => {
    const s = e.target.closest("[data-scale]");
    if (s) { kit.setPrefs({ textScale: Number(s.dataset.scale) }); syncAccess(); return; }
    const b = e.target.closest("[data-pref]");
    if (!b) return;
    const on = b.getAttribute("aria-pressed") !== "true";
    const patch = {
      calm: { calm: on ? "on" : "off" },
      motion: { motion: on ? "reduce" : "full" },
      captions: { captions: on },
      rtl: { dir: on ? "rtl" : "auto" }
    }[b.dataset.pref];
    kit.setPrefs(patch);
    syncAccess();
  });
  syncAccess();

  /* ---------- swatch values, read live from the settings ---------- */
  function fillTokens() {
    const cs = getComputedStyle(document.documentElement);
    document.querySelectorAll("[data-tokens]").forEach((n) => {
      n.textContent = n.dataset.tokens.split(/\s+/).map((t) => cs.getPropertyValue(t).trim()).join(" · ") + (n.dataset.suffix || "");
    });
  }
  fillTokens();
  document.addEventListener("k:prefs", fillTokens);

  /* ---------- speed check ---------- */
  $("#measure").addEventListener("click", async () => {
    const out = $("#measure-out");
    out.textContent = "Measuring...";
    const r = await K.measureFrames({ duration: 4000, scroll: true, scrollTargets: [...deckEl.querySelectorAll(".k-win__body")] });
    out.textContent = `${r.fps} frames a second (slowest frame ${r.worstMs} ms, ${r.slowFrames} frames under 50 a second), waves ${kit.waves && kit.waves.isRunning() ? "running" : "paused"}.`;
  });

  // for the automated checks (test/browser)
  window.__kalmex = { kit, deck, toast, captions, WINDOWS };
})();
