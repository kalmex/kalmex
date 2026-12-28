// Record how the anchor was activated: "keyboard" (including the native button click that Enter or Space
// fires), "mouse" (a mouse or a pen) or "touch". The overlay focus code decides from this, in one place,
// where the focus goes when a list opens.
let last = { path: new WeakSet(), how: null };
let pointer = null;
const openingKeys = new Set(["Enter", " ", "ArrowDown", "ArrowUp"]);
const pointerKind = (type) => (type === "touch" ? "touch" : type === "mouse" || type === "pen" ? "mouse" : null);

export function activationOf(event) {
  const type = event.pointerType ?? event.nativeEvent?.pointerType;
  if (event.type === "keydown") return openingKeys.has(event.key) ? "keyboard" : null;
  if (event.type === "pointerdown") return pointerKind(type);
  if (event.type === "click") {
    if (event.detail === 0 && !type) return "keyboard";
    return pointerKind(type) || pointer || "mouse";
  }
  return null;
}

export function isKeyboardActivation(event) {
  return activationOf(event) === "keyboard";
}

// Start before any trigger opens a Popover, even for a standalone kit part.
if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
  const record = (event) => {
    const how = activationOf(event);
    if (event.type === "pointerdown") pointer = how;
    last = { path: new WeakSet(how ? event.composedPath() : []), how };
  };
  for (const type of ["click", "keydown", "pointerdown"]) document.addEventListener(type, record, true);
}

/** How the anchor was opened: "keyboard", "mouse", "touch", or null when no activation of it was recorded. */
export function openedBy(anchor) {
  // Consume the activation so a later programmatic opening cannot reuse it.
  return anchor && last.path.delete(anchor) ? last.how : null;
}
