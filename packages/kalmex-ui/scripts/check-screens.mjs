// Screen guard: screens never style themselves. Scans screen files for colors, glass, light or any
// inline style written outside the kit, and for long dashes. Use it in CI on every screen folder.
//   node scripts/check-screens.mjs <folder or file> [...]     (default: demo)
// Exit code 1 when something is found. A line may opt out with the comment "k-guard: allow" and a reason.

import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, extname, relative, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const EXT = new Set([".html", ".htm", ".js", ".mjs", ".jsx", ".ts", ".tsx", ".css", ".scss", ".vue", ".svelte"]);
const SKIP_DIRS = new Set(["node_modules", "dist", "build", ".git", "test-results"]);

export const RULES = [
  { id: "color-hex", re: /(^|[^\w&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])/, msg: "color written in a screen" },
  { id: "color-fn", re: /\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color-mix|color)\(/i, msg: "color written in a screen" },
  { id: "glass", re: /backdrop-filter|\bfilter\s*:\s*blur|mix-blend-mode/i, msg: "glass or blend written in a screen" },
  { id: "light", re: /\b(?:box-shadow|text-shadow|drop-shadow|boxShadow|textShadow)\b/i, msg: "glow or shadow written in a screen" },
  { id: "gradient", re: /\b(?:linear|radial|conic)-gradient\(/i, msg: "gradient written in a screen" },
  { id: "shape", re: /\b(?:border-radius|clip-path)\b/i, msg: "shape written in a screen" },
  { id: "inline-style", re: /\sstyle\s*=\s*["'{]/i, msg: "inline style in a screen" },
  { id: "style-block", re: /<style[\s>]/i, msg: "style block in a screen" },
  { id: "style-prop", re: /\.style\.(?!display\b)[a-zA-Z]+\s*=|\.style\.cssText|setProperty\(\s*["'](?!--k-text-scale)/, msg: "script sets a style in a screen" },
  { id: "long-dash", re: /[\u2013\u2014]/, msg: "long dash (use a plain hyphen)" }
];

function walk(p, out) {
  const st = statSync(p);
  if (st.isDirectory()) {
    for (const n of readdirSync(p)) if (!SKIP_DIRS.has(n)) walk(join(p, n), out);
  } else if (EXT.has(extname(p).toLowerCase())) out.push(p);
  return out;
}

/** Check files; returns [{ file, line, rule, text }]. */
export function checkScreens(paths) {
  const found = [];
  for (const file of paths.flatMap((p) => walk(p, []))) {
    const lines = readFileSync(file, "utf8").split(/\r?\n/);
    lines.forEach((text, i) => {
      if (/k-guard:\s*allow/.test(text)) return;
      // SVG icon markup may carry stroke="currentColor" and the like; only kit colors via classes elsewhere
      for (const r of RULES) if (r.re.test(text)) found.push({ file, line: i + 1, rule: r.id, msg: r.msg, text: text.trim().slice(0, 160) });
    });
  }
  return found;
}

const isMain = process.argv[1] && fileURLToPath(import.meta.url).toLowerCase() === process.argv[1].toLowerCase();
if (isMain) {
  const here = dirname(fileURLToPath(import.meta.url));
  const args = process.argv.slice(2);
  const targets = args.length ? args : [join(here, "..", "demo")];
  const found = checkScreens(targets);
  for (const f of found) console.log(`${relative(process.cwd(), f.file)}:${f.line}  ${f.rule}: ${f.msg}\n    ${f.text}`);
  console.log(found.length ? `\n${found.length} problem(s): screens must use kit parts only.` : "screens clean: no colors, glass, light, shapes or styles outside the kit");
  process.exit(found.length ? 1 : 0);
}
