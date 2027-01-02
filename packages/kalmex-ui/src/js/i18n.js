// Every word the kit itself shows goes through these messages, so the app supplies them from its own words file.
// A right-to-left language flips the whole layout.

export const RTL_LANGS = ["ar", "arc", "ckb", "dv", "fa", "he", "iw", "ku", "ps", "sd", "ug", "ur", "yi"];

/** "ltr" or "rtl" for a language tag such as "he", "he-IL", "ar-EG", "en". */
export function dirFor(lang) {
  const base = String(lang || "en").toLowerCase().split(/[-_]/)[0];
  return RTL_LANGS.includes(base) ? "rtl" : "ltr";
}

/** The kit's own words. */
export const EN = {
  "window.more": "More about {title}",
  "window.close": "Close",
  "window.back": "Back",
  "menu.open": "Open {title}",
  "menu.close": "Close {title}",
  "toast.region": "Notices",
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
