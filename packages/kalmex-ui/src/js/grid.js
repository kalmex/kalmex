// The snap grid behind the window manager. Pure functions over plain items { id, x, y, w, h }
// (x and w in columns counted from the start side, y and h in rows). No DOM, tested in Node.

export const DEFAULT_LIMITS = { cols: 12, minW: 2, minH: 1, maxH: 8 };

const int = (n) => Math.round(Number(n) || 0);
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));

export function pick(item) {
  return { id: String(item.id), x: int(item.x), y: int(item.y), w: int(item.w), h: int(item.h) };
}

export function copyLayout(items) {
  return items.map(pick);
}

/** Do two items share any cell? */
export function overlaps(a, b) {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

/** Keep an item inside the grid and its size limits. */
export function clampItem(item, limits = DEFAULT_LIMITS) {
  const { cols, minW, minH, maxH } = { ...DEFAULT_LIMITS, ...limits };
  const w = clamp(int(item.w), Math.min(minW, cols), cols);
  const h = clamp(int(item.h), minH, maxH);
  const x = clamp(int(item.x), 0, cols - w);
  const y = Math.max(0, int(item.y));
  return { ...item, id: String(item.id), x, y, w, h };
}

/**
 * Auto-arrange (gravity): windows are taken in reading order (top to bottom, then from the start
 * side) and each one drops into the highest free place in its own columns. Nothing overlaps and
 * nothing floats in empty space, so what is shown after a drop is exactly what comes back after a
 * reload (arranging an arranged layout changes nothing).
 * firstId: the window just moved or resized; where it ties with another window it goes first, so a
 * window dropped onto another takes that place and the other makes room.
 * Returns a new array in the same order as the input.
 */
export function settle(items, firstId = null) {
  const list = items.map((o) => ({ ...o }));
  const order = [...list].sort((a, b) => a.y - b.y || (a.id === firstId ? -1 : b.id === firstId ? 1 : 0) || a.x - b.x);
  const placed = [];
  for (const o of order) {
    let y = 0;
    while (placed.some((p) => overlaps({ ...o, y }, p))) y++;
    o.y = y;
    placed.push(o);
  }
  return list;
}

/** True when no two items overlap and all are inside the grid. */
export function isValidLayout(items, limits = DEFAULT_LIMITS) {
  const { cols } = { ...DEFAULT_LIMITS, ...limits };
  for (let i = 0; i < items.length; i++) {
    const a = items[i];
    if (a.x < 0 || a.y < 0 || a.w < 1 || a.h < 1 || a.x + a.w > cols) return false;
    for (let j = i + 1; j < items.length; j++) if (overlaps(a, items[j])) return false;
  }
  return true;
}

/** Rows used by the layout. */
export function rowsUsed(items) {
  return items.reduce((m, o) => Math.max(m, o.y + o.h), 0);
}

/** Reading order (top to bottom, then from the start side): the phone stack and the tab order. */
export function readingOrder(items) {
  return [...items].sort((a, b) => a.y - b.y || a.x - b.x).map((o) => o.id);
}

/**
 * Put one window at a target cell (where the pointer dropped it), then auto-arrange. The target row
 * decides its place in the reading order; gravity then sets the final row, the same rule as loading.
 */
export function place(items, next, limits = DEFAULT_LIMITS) {
  const target = clampItem(next, limits);
  return settle(items.map((o) => (o.id === target.id ? target : o)), target.id);
}

/**
 * Keyboard move by whole cells. Sideways moves one column. Up or down moves to the next place where the
 * window really lands higher or lower (past the window above or below it); at the end nothing changes.
 */
export function moveBy(items, id, dx, dy, limits = DEFAULT_LIMITS) {
  const o = items.find((q) => q.id === id);
  if (!o) return items;
  if (!dy) return place(items, { ...o, x: o.x + dx }, limits);
  const far = rowsUsed(items) + o.h + 1;
  for (let step = 1; step <= far; step++) {
    const ty = o.y + dy * step;
    if (ty < 0) break;
    const next = place(items, { ...o, x: o.x + dx, y: ty }, limits);
    const n = next.find((q) => q.id === id);
    if (dy > 0 ? n.y > o.y : n.y < o.y) return next;
  }
  return items;
}

/** Keyboard resize by whole cells. */
export function resizeBy(items, id, dw, dh, limits = DEFAULT_LIMITS) {
  const o = items.find((q) => q.id === id);
  if (!o) return items;
  const L = { ...DEFAULT_LIMITS, ...limits };
  const w = clamp(o.w + dw, Math.min(L.minW, L.cols), L.cols - o.x);
  return place(items, { ...o, w, h: o.h + dh }, limits);
}

/** Size of one column in pixels. m: { width, cols, gap } */
export function columnWidth(m) {
  return (m.width - m.gap * (m.cols - 1)) / m.cols;
}

/**
 * Where an item sits on screen. m: { width, cols, gap, row }. rtl mirrors the columns.
 * Returns { left, top, width, height } in pixels.
 */
export function toRect(item, m, rtl = false) {
  const cw = columnWidth(m);
  const col = rtl ? m.cols - item.x - item.w : item.x;
  return {
    left: col * (cw + m.gap),
    top: item.y * (m.row + m.gap),
    width: item.w * cw + (item.w - 1) * m.gap,
    height: item.h * m.row + (item.h - 1) * m.gap
  };
}

/** Height of the whole grid in pixels. */
export function gridHeight(items, m) {
  const rows = rowsUsed(items);
  return rows ? rows * (m.row + m.gap) - m.gap : 0;
}

/**
 * Pointer drag to grid cells. start: the item when the drag began; mode: "move" | "size";
 * dx, dy: pointer travel in pixels (dx already flipped for right to left); m: metrics.
 */
export function fromPointer(start, mode, dx, dy, m, limits = DEFAULT_LIMITS) {
  const L = { ...DEFAULT_LIMITS, ...limits, cols: m.cols };
  const cw = columnWidth(m);
  if (mode === "move") {
    return {
      ...start,
      x: clamp(Math.round(start.x + dx / (cw + m.gap)), 0, L.cols - start.w),
      y: Math.max(0, Math.round(start.y + dy / (m.row + m.gap)))
    };
  }
  return {
    ...start,
    w: clamp(Math.round(start.w + dx / (cw + m.gap)), Math.min(L.minW, L.cols), L.cols - start.x),
    h: clamp(Math.round(start.h + dy / (m.row + m.gap)), L.minH, L.maxH)
  };
}

/**
 * Bring a saved layout back safely: known windows keep their saved place (kept inside the grid),
 * windows that no longer exist are dropped, new windows take their default place, then auto-arrange.
 * Anything malformed falls back to the defaults.
 */
export function restoreLayout(saved, defaults, limits = DEFAULT_LIMITS) {
  const base = copyLayout(defaults).map((o) => clampItem(o, limits));
  if (!Array.isArray(saved)) return settle(base);
  const byId = new Map();
  for (const s of saved) {
    if (!s || typeof s !== "object" || s.id == null) continue;
    const nums = ["x", "y", "w", "h"].every((k) => Number.isFinite(Number(s[k])));
    if (nums) byId.set(String(s.id), s);
  }
  const merged = base.map((d) => (byId.has(d.id) ? clampItem({ ...pick(byId.get(d.id)), id: d.id }, limits) : d));
  return settle(merged);
}

/** Are two layouts the same? */
export function sameLayout(a, b) {
  if (a.length !== b.length) return false;
  const m = new Map(a.map((o) => [o.id, o]));
  return b.every((o) => {
    const p = m.get(o.id);
    return p && p.x === o.x && p.y === o.y && p.w === o.w && p.h === o.h;
  });
}
