// A document laid out for print (S28 - CHAT-EXCHANGE-WINDOW: Share as PDF and JPG). ONE layout of a document's text,
// read by the kit's one markdown parser (markdown.js markdownBlocks, the same blocks the Markdown part draws), and one
// painter that draws it on a canvas, in A4 pages: a JPG is one page, a PDF all of them (the app embeds each painted page
// in the PDF, with the words and the links of its ops over it). Pure: the caller gives how a text measures (a canvas's
// measureText) and the paper's colours (the --k-print-* settings of tokens.css); nothing here reads the page.
import { fromRight, inlineLine, inlinePlain, markdownBlocks } from "./markdown.js";

/** A4 at 150 dots an inch, and its margin. */
export const PAGE = Object.freeze({ width: 1240, height: 1754, margin: 110 });

const SIZE = { title: 46, h1: 38, h2: 33, h3: 29, body: 26, small: 21, code: 22 };
const LEAD = 1.5;          // line height, times the size
const GAP = 22;            // between two blocks
const INDENT = 44;         // a list item's text, a quote's text
const PAD = 10;            // each side of a table's cell
const LABEL = 170;         // a table's column of short labels keeps two or three words a line

const font = (fonts, kind, weight = 400, em = false) => `${em ? "italic " : ""}${weight} ${SIZE[kind]}px ${kind === "code" ? fonts.mono : fonts.sans}`;
/** One font of each face a document uses: loaded before the layout, a line is measured in the letters it is painted in. */
export const documentFaces = (fonts) => [font(fonts, "body"), font(fonts, "h1", 700), font(fonts, "code")];

const letters = (text) => Array.from(new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(text), (s) => s.segment);
/** Where a line of words is cut into lines no wider than `width`: [from, to] of each (a word longer than a line is cut
 *  between two letters, never inside one). wide(from, to): how wide that part of it is. */
function cuts(words, width, wide) {
  const out = [];
  let line = null;
  for (const { 0: word, index } of words.matchAll(/\S+/g)) {
    const end = index + word.length;
    if (line && wide(line[0], end) <= width) { line[1] = end; continue; }
    if (line) out.push(line);
    line = [index, end];
    if (wide(index, end) <= width) continue;
    line = [index, index];
    for (const letter of letters(word)) {
      const next = line[1] + letter.length;
      if (line[1] > line[0] && wide(line[0], next) > width) { out.push(line); line = [line[1], next]; }
      else line[1] = next;
    }
  }
  return [...out, line || [0, 0]];
}

/** The words of a text in one font cut into lines no wider than `width`; each line of the text starts a new one. */
export function wrap(text, width, measure, f) {
  return String(text ?? "").split("\n").flatMap((para) => {
    const words = para.split(/\s+/).filter(Boolean).join(" ");
    return cuts(words, width, (from, to) => measure(words.slice(from, to), f)).map(([from, to]) => words.slice(from, to));
  });
}

/** How wide each column of a table is, so that the table is as short as it can be in `room`: a column of short labels
 *  gives its room to one of long texts. rows: the widths of the words of every cell. No column is narrower than its longest
 *  word while the room allows it. */
function columnWidths(rows, room, space) {
  const cols = rows[0].map((_, k) => k);
  const sum = (list) => list.reduce((a, b) => a + b, 0);
  const most = (k, of) => Math.ceil(Math.max(...rows.map((r) => of(r[k])))) + 1;
  const full = cols.map((k) => most(k, (words) => sum(words) + space * Math.max(0, words.length - 1)));     // on one line
  const spread = (widths, by) => widths.map((w, k) => w + (room - sum(widths)) * by[k] / sum(by));
  if (sum(full) <= room) return spread(full, full);
  const word = cols.map((k) => most(k, (words) => Math.max(0, ...words)));
  if (sum(word) > room) {                               // not even its longest words fit: the narrow columns do, the others share the rest
    const widths = [];
    let left = room, open = cols.toSorted((a, b) => word[a] - word[b]);
    while (open.length) {
      const k = open.shift();
      widths[k] = Math.min(word[k], left / (open.length + 1));
      left -= widths[k];
    }
    return widths;
  }
  const label = cols.map((k) => Math.max(word[k], Math.min(full[k], LABEL)));
  const least = sum(label) <= room ? label : spread(word, cols.map((k) => label[k] - word[k]));
  const widths = spread(least, cols.map((k) => full[k] - word[k] + 1));
  const known = cols.map(() => new Map());
  const lines = (k, width) => {                         // of every row's cell in column k
    if (!known[k].has(width)) known[k].set(width, rows.map((r) => {
      let n = 1, x = -space;
      for (const w of r[k]) { if (x + space + w > width) { n += 1; x = w; } else x += space + w; }
      return n;
    }));
    return known[k].get(width);
  };
  const height = (list) => {
    const its = cols.map((k) => lines(k, list[k]));
    return sum(rows.map((_, r) => Math.max(...its.map((c) => c[r])) + sum(its.map((c) => c[r])) / 1000));
  };
  for (const step of [160, 80, 40, 20, 10]) {
    for (let now = height(widths), best = true; best;) {
      best = null;
      for (const a of cols) for (const b of cols) {
        if (a === b || widths[a] - step < least[a]) continue;
        const next = widths.with(a, widths[a] - step).with(b, widths[b] + step);
        const h = height(next);
        if (h < now) { now = h; best = next; }
      }
      if (best) widths.splice(0, cols.length, ...best);
    }
  }
  return widths;
}

/** The document as items placed one under the other: each { h, ops, keep, head } (ops at y relative to the item's top;
 *  keep: never the last item of a page, a heading stays with what follows; head: a table's head, put again over the item
 *  when it starts a page). room: the height of a page inside its margins, no item is taller. */
function items({ title, meta, text, sentenceEnds, frame }, inner, x0, room, measure, fonts) {
  const list = [];
  const rtl = fromRight(text || title);            // the document's side; a text of the other script in it keeps its own
  const f = (kind, weight, em) => font(fonts, kind, weight, em);
  const ownSide = (plain) => rtl || fromRight(plain);
  // The lines of a text (inlineLine) in a column, each with its own parts, bold and italic in their fonts; x is the left
  // edge of the painted line. right: the column's lines end at its right edge.
  const within = (parts, kind, weight, from, to) => parts.filter((p) => p.from < to && p.to > from).map(({ strong, em, href, ...p }) => (
    { from: Math.max(p.from, from), to: Math.min(p.to, to), font: f(kind, strong ? 700 : weight, em), ...(href ? { href } : {}) }));
  const widthOf = ({ text: plain, parts }, kind, weight) => (from, to) => within(parts, kind, weight, from, to)
    .reduce((sum, p) => sum + measure(plain.slice(p.from, p.to), p.font), 0);
  const column = (said, kind, weight, x, width, right) => {
    const { text: plain, parts } = said;
    const own = ownSide(plain) ? { rtl: true } : {};
    const wide = widthOf(said, kind, weight);
    return cuts(plain, width, wide).map(([from, to]) => {
      const its = within(parts, kind, weight, from, to).map((p) => ({ ...p, from: p.from - from, to: p.to - from }));
      return { type: "text", text: plain.slice(from, to), font: its.length === 1 ? its[0].font : f(kind, weight),
        x: right ? x + width - wide(from, to) : x, ...own, parts: its };
    });
  };
  const lines = (words, kind, { weight = 400, color = "ink", indent = 0, keep = false, bar = false, mark = "" } = {}) => {
    const h = Math.round(SIZE[kind] * LEAD);
    const y = Math.round(h * 0.75);
    const said = inlineLine(words);
    const right = ownSide(said.text);              // the side the text starts at: its indent, its mark and its bar stand there
    column(said, kind, weight, right ? x0 : x0 + indent, inner - indent, right).forEach((line, i, { length }) => {
      const ops = [{ ...line, y, color }];
      if (mark && !i) {
        const its = { type: "text", x: right ? x0 + inner - 8 - measure(mark, f(kind)) : x0 + 8, y, text: mark, font: f(kind), color: "muted", rtl: right, mark: true };
        ops.splice(right ? 1 : 0, 0, its);         // the ops of one line stand from left to right
      }
      if (bar) ops.push({ type: "bar", x: right ? x0 + inner - 3 : x0, y: 0, h, color: "rule" });
      list.push({ h, ops, keep: keep || (length > 1 && (!i || i === length - 2)) });      // no line of a paragraph alone on a page
    });
  };
  const gap = (h = GAP) => list.push({ h, ops: [], gap: true });
  if (frame && title) {
    // the framed paper (owner, 27 Dec: "make it professional"): the title in the deep colour, a short golden line under it
    lines(title, "title", { weight: 700, color: "deep", keep: true });
    gap(16);
    list.push({ h: 5, ops: [{ type: "box", x: rtl ? x0 + inner - 96 : x0, y: 0, w: 96, h: 5, color: "gold" }], keep: true });
    gap(meta ? 14 : GAP + 12);
    if (meta) { lines(meta, "small", { color: "muted", keep: true }); gap(GAP + 6); }
  } else if (title) { lines(title, "title", { weight: 700, keep: true }); }
  if (meta && !frame) { gap(6); lines(meta, "small", { color: "muted", keep: true }); }
  if ((title || meta) && !frame) { gap(14); list.push({ h: 2, ops: [{ type: "rule", x: x0, y: 0, w: inner, color: "rule" }] }); gap(GAP + 6); }
  const blocks = markdownBlocks(text, sentenceEnds ? { sentenceEnds } : {});
  // A report that opens with its own title as a heading: the title above already says it.
  const same = (a, b) => inlinePlain(a).trim().toLowerCase() === inlinePlain(b).trim().toLowerCase();
  if (title && blocks[0] && blocks[0].type === "heading" && same(blocks[0].text, title)) blocks.shift();
  for (const b of blocks) {
    if (b.type === "heading") {
      gap(frame ? (b.level === 3 ? 8 : 18) : b.level === 1 ? 12 : 6);
      lines(b.text, `h${b.level}`, { weight: 700, color: !frame ? "accent" : b.level === 2 ? "accent" : "deep", keep: true });
    } else if (b.type === "paragraph") {
      for (const p of b.text.split("\n")) lines(p, "body");
    } else if (b.type === "list") {
      b.items.forEach((item, i) => {
        lines(item, "body", { indent: INDENT, mark: b.ordered ? `${(b.start || 1) + i}.` : "•" });
      });
    } else if (b.type === "quote") {
      lines(b.text, "body", { indent: INDENT / 2, color: "muted", bar: true });
    } else if (b.type === "code") {
      const h = Math.round(SIZE.code * LEAD);
      for (const line of wrap(b.text, inner - 32, measure, f("code"))) {
        list.push({ h, ops: [{ type: "box", x: x0, y: 0, w: inner, h, color: "code" },
          { type: "text", x: x0 + 16, y: Math.round(h * 0.75), text: line, font: f("code"), color: "ink" }] });
      }
    } else if (b.type === "table") {
      const h1 = Math.round(SIZE.small * LEAD);
      const rows = [b.head, ...b.rows].map((cells, i) => b.head.map((_, k) => ({ said: inlineLine(cells[k]), weight: i ? 400 : 700 })));
      const widths = columnWidths(rows.map((row) => row.map(({ said, weight }) => {
        const wide = widthOf(said, "small", weight);
        return Array.from(said.text.matchAll(/\S+/g), (m) => wide(m.index, m.index + m[0].length));
      })), inner - 2 * PAD * b.head.length, measure(" ", f("small")));
      const starts = widths.map((_, k) => widths.slice(0, k).reduce((x, w) => x + w + 2 * PAD, 0));
      let head;
      for (const [i, row] of rows.entries()) {
        const wrapped = row.map(({ said, weight }, k) => column(said, "small", weight,
          x0 + PAD + (rtl ? inner - starts[k] - widths[k] - 2 * PAD : starts[k]), widths[k], rtl));
        const n = Math.max(1, ...wrapped.map((w) => w.length));
        const most = Math.max(1, Math.floor((room - (head ? head.h : 0) - 2 * PAD - 2) / h1));     // a row taller than a page goes on on the next
        for (let from = 0; from < n; from += most) {
          const its = Math.min(most, n - from), last = from + its === n;
          const ops = wrapped.flatMap((cell) => cell.slice(from, from + its)
            .map((line, j) => ({ ...line, y: PAD + j * h1 + Math.round(h1 * 0.75), color: "ink" })));
          if (frame && !i) ops.unshift({ type: "box", x: x0, y: 0, w: inner, h: its * h1 + 2 * PAD, color: "tint" });
          if (last) ops.push({ type: "rule", x: x0, y: its * h1 + 2 * PAD, w: inner, color: "rule" });
          list.push({ h: its * h1 + 2 * PAD + 2, ops, keep: !i, head });
        }
        if (!i) head = list.at(-1);
      }
    } else if (b.type === "rule") {
      list.push({ h: 2, ops: [{ type: "rule", x: x0, y: 0, w: inner, color: "rule" }] });
    }
    gap();
  }
  while (list.length && list.at(-1).gap) list.pop();
  return list;
}

const HEAD = 96;           // the framed paper's head: the business and the time, or on later pages the business and the title
const FOOT = 74;           // its foot: who made it, and the page's number
const RING = 11;           // Kalmex's ring

/** The frame of one page: `frame` = { business, when, madeBy, page: (number, of) => text }. Its texts keep to the paper's margins. */
function framed({ title, frame }, n, of, width, margin, pageHeight, measure, fonts) {
  const f = (kind, weight) => font(fonts, kind, weight), inner = width - 2 * margin, ops = [];
  const cut = (text, face, room) => {               // one line: what has no room ends with three dots
    const all = letters(String(text || "").replace(/\s+/g, " ").trim());
    let some = all;
    while (some.length > 1 && measure(some.join("") + (some.length < all.length ? "..." : ""), face) > room) some = some.slice(0, -1);
    return some.join("").trimEnd() + (some.length < all.length ? "..." : "");
  };
  const say = (words, face, color, y, end, room) => {
    const text = cut(words, face, room);
    if (!text) return 0;
    const w = measure(text, face);
    ops.push({ type: "text", text, font: face, color, x: end === "right" ? margin + inner - w : end, y, ...(fromRight(text) ? { rtl: true } : {}), parts: [{ from: 0, to: text.length, font: face }] });
    return w;
  };
  ops.push({ type: "box", x: 0, y: 0, w: width, h: 10, color: "deep" });
  const y = margin - 18;
  if (n === 1) {
    const time = say(frame.when, f("small"), "muted", y, "right", inner * 0.45);
    say(frame.business, f("h3", 700), "deep", y, margin, inner - time - 40);
  } else {
    const half = inner / 2 - 20;
    say(frame.business, f("small", 700), "deep", y, margin, half);
    say(title, f("small"), "muted", y, "right", half);
  }
  ops.push({ type: "rule", x: margin, y: margin + 8, w: inner, color: "rule" });
  const foot = pageHeight - 58;
  ops.push({ type: "rule", x: margin, y: foot - 38, w: inner, color: "rule" });
  ops.push({ type: "ring", x: margin + RING, y: foot - 7, r: RING - 2, color: "gold" });
  say(frame.madeBy, f("small"), "muted", foot, margin + 2 * RING + 12, inner * 0.6);
  say(frame.page(n, of), f("small"), "muted", foot, "right", inner * 0.3);
  return ops;
}

/**
 * Lay a document out. doc: { title, meta, text, sentenceEnds, frame } (frame: the business's own paper, see framed); measure(text, font) -> width in px; fonts: { sans,
 * mono } (font families); width, margin and pageHeight: the paper, A4. -> { width, pages: [{ height, ops }] }, every op in
 * page coordinates and in reading order. A text op: { text, x (its left edge), y (its baseline), font, color, rtl,
 * parts: [{ from, to, font, href }] (places in text, each part in its own font, href on a link) }.
 */
export function layoutDocument(doc, { measure, fonts = { sans: "sans-serif", mono: "monospace" }, width = PAGE.width,
  margin = PAGE.margin, pageHeight = PAGE.height } = {}) {
  const top = doc.frame ? margin + HEAD - 30 : margin;
  const bottom = pageHeight - (doc.frame ? Math.max(margin, FOOT + 48) : margin);
  const all = items(doc, width - 2 * margin, margin, bottom - top, measure, fonts);
  const pages = [{ height: pageHeight, ops: [] }];
  let y = top;
  const put = (it) => {
    for (const op of it.ops) pages.at(-1).ops.push({ ...op, y: op.y + y });
    y += it.h;
  };
  for (const [i, it] of all.entries()) {
    // a heading and a table's head keep the first line of what follows them on their page, however many stand one after
    // another (a heading of two lines, a heading over a table); the gaps between count with them
    let need = it.h;
    for (let j = i; all[j + 1] && (all[j].keep || (it.keep && all[j].gap)); j += 1) need += all[j + 1].h;
    if (y + need > bottom && y > top) {
      pages.push({ height: pageHeight, ops: [] });
      y = top;
      if (it.head) put(it.head);
    }
    if (!it.gap || y > top) put(it);                      // no gap at the top of a page
  }
  if (doc.frame) pages.forEach((page, i) => page.ops.unshift(...framed(doc, i + 1, pages.length, width, margin, pageHeight, measure, fonts)));
  return { width, pages };
}

/** Paint one laid-out page on a canvas 2D context, a link in the accent colour. A text op of more than one part needs its
 *  pieces first ({ text, x, font, rtl, href }): only the browser knows where each stands in a line of two directions
 *  (the app's documentLetters.js). colors: { paper, ink, muted, accent, rule, code, deep, gold, tint } (CSS colours). */
export function paintPage(ctx, page, width, colors) {
  ctx.fillStyle = colors.paper;
  ctx.fillRect(0, 0, width, page.height);
  ctx.textBaseline = "alphabetic";
  ctx.textAlign = "left";
  for (const op of page.ops) {
    ctx.fillStyle = colors[op.color] || colors.ink;
    if (op.type === "text") {
      for (const piece of op.pieces || [op]) {
        if (piece.href) ctx.fillStyle = colors.accent;
        ctx.font = piece.font;
        ctx.direction = piece.rtl ? "rtl" : "ltr";
        ctx.fillText(piece.text, piece.x, op.y);
        if (piece.href) ctx.fillStyle = colors[op.color] || colors.ink;
      }
    }
    else if (op.type === "rule") ctx.fillRect(op.x, op.y, op.w, 2);
    else if (op.type === "bar") ctx.fillRect(op.x, op.y, 3, op.h);
    else if (op.type === "box") ctx.fillRect(op.x, op.y, op.w, op.h);
    else if (op.type === "ring") {
      ctx.strokeStyle = colors[op.color] || colors.ink;
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.arc(op.x, op.y, op.r, 0, 2 * Math.PI);
      ctx.stroke();
    }
  }
}
