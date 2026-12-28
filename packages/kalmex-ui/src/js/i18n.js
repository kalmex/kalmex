// Language-ready: every word the kit itself shows or speaks goes through these messages, so a
// language pack replaces them in one place. Right-to-left languages flip the whole layout.

export const RTL_LANGS = ["ar", "arc", "ckb", "dv", "fa", "he", "iw", "ku", "ps", "sd", "ug", "ur", "yi"];

/** "ltr" or "rtl" for a language tag such as "he", "he-IL", "ar-EG", "en". */
export function dirFor(lang) {
  const base = String(lang || "en").toLowerCase().split(/[-_]/)[0];
  return RTL_LANGS.includes(base) ? "rtl" : "ltr";
}

/** The kit's own words in English. A language pack supplies the same keys. */
export const EN = {
  "window.more": "More about {title}",
  "window.close": "Close",
  "window.back": "Back",
  "menu.open": "Open {title}",
  "menu.close": "Close {title}",
  "window.open": "Open {center}",
  "window.move": "{title}, move or resize",
  "deck.help": "To arrange a window, focus its title and press Enter. Arrow keys move it one cell, Shift and arrow keys resize it, Enter drops it, Escape puts it back.",
  "deck.grabbed": "{title} picked up. Column {col}, row {row}, {w} columns wide, {h} rows tall.",
  "deck.moved": "{title}: column {col}, row {row}.",
  "deck.resized": "{title}: {w} columns wide, {h} rows tall.",
  "deck.dropped": "{title} dropped. Layout saved.",
  "deck.cancelled": "{title} is back where it was.",
  "deck.saved": "Layout saved",
  "deck.reset": "Back to the default layout",
  "deck.resetButton": "Reset layout",
  "captions.region": "What Kalmex says",
  "captions.speaker": "Kalmex",
  "toast.region": "Notices",
  "choice.earlier": "Earlier",
  "choice.later": "Later",
  "field.reveal": "Show password",
  "link.newTab": "(opens in a new tab)",
  "code.checking": "Checking..."
};

/** Fill {name} slots. Missing values stay visible as {name} so gaps are easy to spot. */
export function format(template, vars = {}) {
  return String(template).replace(/\{(\w+)\}/g, (m, k) => (vars[k] == null ? m : String(vars[k])));
}

/** Make a translator. Unknown keys fall back to English, then to the key itself. */
export function createMessages(pack = {}, fallback = EN) {
  const table = { ...fallback, ...pack };
  const t = (key, vars) => format(table[key] ?? key, vars);
  t.table = table;
  return t;
}

/** Numbers in the person's language (thousands separators, decimals). */
export function formatNumber(n, lang = "en", opts = {}) {
  try {
    return new Intl.NumberFormat(lang, opts).format(n);
  } catch {
    return String(n);
  }
}
