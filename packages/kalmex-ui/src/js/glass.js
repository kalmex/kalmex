/** The approved glass draws its own rim. Never install SVGs or travelling lights. */
export function glassFrame(el) {
  if (!el.classList.contains("k-glass")) return false;
  el.querySelectorAll(":scope > svg.k-fr, :scope > svg.k-bl").forEach((svg) => svg.remove());
  const inner = el.querySelector(":scope > .k-in");
  if (inner) inner.style.removeProperty("clip-path");
  if (el._k) { el._k.lite = null; el._k.moves = false; el._k.hasPieces = false; }
  return true;
}

/** glass: true (cyan glass), "input" (the message box) or "gold" (a pending approval only; a gold tone alone stays cyan). */
export function glassClass(glass) {
  return glass ? " k-glass" + (glass === "input" ? " k-glass--input" : "") + (glass === "gold" ? " k-glass--gold" : "") : "";
}
