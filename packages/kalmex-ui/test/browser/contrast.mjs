// Text contrast on the rendered page, for every visible text run (and every placeholder): the page is
// shot once with the text hidden, the pixels behind each run are combined with its color, and WCAG
// contrast is taken per pixel. A run passes when the median of its pixels reaches 4.5.

const HIDE = `*{color:transparent!important;-webkit-text-fill-color:transparent!important;text-shadow:none!important}
::placeholder{color:transparent!important}
.k-chip::before,.k-dot,.k-list li::before,.k-btn[aria-pressed]>.k-in::after{visibility:hidden!important}`;

async function collect(page) {
  return page.evaluate(() => {
    const runs = [];
    const toRgb = (v) => {
      const m = v.match(/color\(srgb ([\d.e-]+) ([\d.e-]+) ([\d.e-]+)(?: \/ ([\d.]+))?\)/);
      if (m) return { r: m[1] * 255, g: m[2] * 255, b: m[3] * 255, a: m[4] == null ? 1 : +m[4] };
      const n = v.match(/[\d.]+/g).map(Number);
      return { r: n[0], g: n[1], b: n[2], a: n.length > 3 ? n[3] : 1 };
    };
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    // notices float above the page: text under them is covered (blurred), not read
    const covers = [...document.querySelectorAll(".k-toast.is-on, .k-captions.is-on")].map((e) => e.getBoundingClientRect());
    const covered = (r) => covers.some((c) => r.left < c.right && c.left < r.right && r.top < c.bottom && c.top < r.bottom);
    let n;
    while ((n = walker.nextNode())) {
      if (!n.data.trim()) continue;
      const el = n.parentElement;
      if (!el || el.closest("[hidden], .k-sr, svg, script, style, canvas")) continue;
      const cs = getComputedStyle(el);
      if (cs.visibility === "hidden" || cs.display === "none") continue;
      let op = 1;
      for (let e = el; e; e = e.parentElement) op *= +getComputedStyle(e).opacity;
      if (op < 0.05) continue;
      const range = document.createRange();
      range.selectNodeContents(n);
      const rects = [...range.getClientRects()].filter((r) => r.width > 2 && r.height > 4);
      const clips = [];
      for (let e = el; e && e !== document.body; e = e.parentElement) {
        const c = getComputedStyle(e);
        if (c.overflowX !== "visible" || c.overflowY !== "visible" || (c.clipPath && c.clipPath !== "none")) clips.push(e.getBoundingClientRect());
      }
      for (const r0 of rects) {
        let l = r0.left, t = r0.top, rr = r0.right, b = r0.bottom;
        for (const c of clips) { l = Math.max(l, c.left); t = Math.max(t, c.top); rr = Math.min(rr, c.right); b = Math.min(b, c.bottom); }
        l = Math.max(l, 0); t = Math.max(t, 0); rr = Math.min(rr, innerWidth); b = Math.min(b, innerHeight);
        if (rr - l < 2 || b - t < 4 || (rr - l) * (b - t) < 0.6 * r0.width * r0.height) continue;
        if (!el.closest(".k-toast, .k-captions") && covered(r0)) continue;
        runs.push({ text: n.data.trim().slice(0, 40), cls: String(el.className || el.tagName).slice(0, 40), color: toRgb(cs.color), op, x: l, y: t, w: rr - l, h: b - t });
      }
    }
    for (const inp of document.querySelectorAll("input[placeholder]")) {
      if (inp.value || !inp.offsetParent) continue;
      const pcs = getComputedStyle(inp, "::placeholder"), ics = getComputedStyle(inp);
      const b = inp.getBoundingClientRect();
      const c = document.createElement("canvas").getContext("2d");
      c.font = `${ics.fontWeight} ${ics.fontSize} ${ics.fontFamily}`;
      const tw = Math.min(c.measureText(inp.placeholder).width, b.width - parseFloat(ics.paddingLeft));
      const fs = parseFloat(ics.fontSize);
      const x = b.left + parseFloat(ics.paddingLeft), y = b.top + b.height / 2 - fs * 0.6;
      if (y > 0 && y + fs < innerHeight) runs.push({ text: "placeholder: " + inp.placeholder.slice(0, 28), cls: "input", color: toRgb(pcs.color), op: +pcs.opacity || 1, x, y, w: tw, h: fs * 1.2 });
    }
    return runs;
  });
}

/** Measure every text run in the current viewport. */
export async function measureView(page, label) {
  const runs = await collect(page);
  const style = await page.addStyleTag({ content: HIDE });
  await page.waitForTimeout(60);
  const bg = await page.screenshot();
  await style.evaluate((s) => s.remove());
  await page.waitForTimeout(40);
  const res = await page.evaluate(async ([u, list]) => {
    const img = await new Promise((r) => { const i = new Image(); i.onload = () => r(i); i.src = u; });
    const c = document.createElement("canvas");
    c.width = img.width; c.height = img.height;
    const x = c.getContext("2d");
    x.drawImage(img, 0, 0);
    const D = x.getImageData(0, 0, c.width, c.height).data;
    const lin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    const L = (r, g, b) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
    const ratio = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    return list.map((t) => {
      const cs = [];
      const x0 = Math.max(0, Math.floor(t.x)), x1 = Math.min(c.width - 1, Math.ceil(t.x + t.w));
      const y0 = Math.max(0, Math.floor(t.y)), y1 = Math.min(c.height - 1, Math.ceil(t.y + t.h));
      const a = t.color.a * t.op;
      for (let yy = y0; yy <= y1; yy++) {
        for (let xx = x0; xx <= x1; xx++) {
          const i = (yy * c.width + xx) * 4;
          const fr = t.color.r * a + D[i] * (1 - a), fg = t.color.g * a + D[i + 1] * (1 - a), fb = t.color.b * a + D[i + 2] * (1 - a);
          cs.push(ratio(L(fr, fg, fb), L(D[i], D[i + 1], D[i + 2])));
        }
      }
      cs.sort((p, q) => p - q);
      return { text: t.text, cls: t.cls, median: cs[Math.floor(cs.length / 2)], worst5: cs[Math.floor(cs.length * 0.05)] };
    });
  }, ["data:image/png;base64," + bg.toString("base64"), runs]);
  return res.map((r) => ({ ...r, view: label }));
}

/** Scroll through the whole page, measuring each viewport. */
export async function sweep(page, label) {
  const out = [];
  const H = await page.evaluate(() => document.documentElement.scrollHeight);
  const vh = page.viewportSize().height;
  for (let y = 0; y < H; y += Math.floor(vh * 0.8)) {
    await page.evaluate((yy) => scrollTo(0, yy), y);
    await page.mouse.move(1, 1);
    await page.waitForTimeout(250);
    out.push(...await measureView(page, `${label}@${y}`));
  }
  return out;
}

/** Keep the lowest measurement of each distinct text run. */
export function lowest(results) {
  const by = new Map();
  for (const r of results) {
    const k = r.text + "|" + r.cls;
    if (!by.has(k) || by.get(k).median > r.median) by.set(k, r);
  }
  return [...by.values()].sort((a, b) => a.median - b.median);
}

/** Every screen of the demo: home (whole page, every More open), toast and captions, every center. */
export async function measureDemo(page) {
  await page.evaluate(() => document.querySelectorAll(".k-win__more").forEach((m) => { m.hidden = false; }));
  await page.waitForTimeout(250);
  const results = await sweep(page, "home");
  await page.evaluate(() => { window.__kalmex.toast.show("Layout saved"); window.__kalmex.captions.say("I'm listening. Ask me anything about the business."); });
  await page.waitForTimeout(600);
  results.push(...await measureView(page, "toast and captions"));
  await page.evaluate(() => { window.__kalmex.toast.hide(); window.__kalmex.captions.clear(); });
  await page.waitForTimeout(450);
  for (const id of ["money", "needs", "leads", "today", "insight", "loops", "inbox"]) {
    await page.evaluate((i) => { location.hash = "center=" + i; }, id);
    await page.waitForTimeout(450);
    results.push(...await measureView(page, "center " + id));
  }
  await page.evaluate(() => { location.hash = ""; });
  await page.waitForTimeout(300);
  return { all: lowest(results), samples: results.length };
}
