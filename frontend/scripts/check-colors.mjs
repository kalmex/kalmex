// Color guard for the app: no hard-coded color anywhere in the shipped app code. Every color is a kit
// setting (packages/kalmex-ui/src/tokens.css), named as var(--k-...) or through the HUD helpers
// (src/hud/tokens.js). Run: node scripts/check-colors.mjs [folders]   (exit 1 on any finding)
//
// Found: hex colors (#22d3ee), color functions with literal values (rgb(34 211 238), hsl(...),
// color(srgb ...)), color-mix() of anything but kit settings and transparent, CSS color names used as
// values ('white', black), and three.js number colors (0x22d3ee). A line can opt out with the comment
// "color-lint: allow" and a reason (used for parsers that read colors, never to paint one).

import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, extname, relative, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const EXT = new Set(['.js', '.jsx', '.mjs', '.css', '.html'])
const SKIP = new Set(['node_modules', 'dist', 'test-results'])

const NAMED = ['aliceblue', 'antiquewhite', 'aqua', 'aquamarine', 'azure', 'beige', 'bisque', 'black', 'blanchedalmond', 'blue', 'blueviolet',
  'brown', 'burlywood', 'cadetblue', 'chartreuse', 'chocolate', 'coral', 'cornflowerblue', 'cornsilk', 'crimson', 'cyan', 'darkblue', 'darkcyan',
  'darkgoldenrod', 'darkgray', 'darkgreen', 'darkgrey', 'darkkhaki', 'darkmagenta', 'darkolivegreen', 'darkorange', 'darkorchid', 'darkred',
  'darksalmon', 'darkseagreen', 'darkslateblue', 'darkslategray', 'darkslategrey', 'darkturquoise', 'darkviolet', 'deeppink', 'deepskyblue',
  'dimgray', 'dimgrey', 'dodgerblue', 'firebrick', 'floralwhite', 'forestgreen', 'fuchsia', 'gainsboro', 'ghostwhite', 'gold', 'goldenrod', 'gray',
  'green', 'greenyellow', 'grey', 'honeydew', 'hotpink', 'indianred', 'indigo', 'ivory', 'khaki', 'lavender', 'lavenderblush', 'lawngreen',
  'lemonchiffon', 'lightblue', 'lightcoral', 'lightcyan', 'lightgoldenrodyellow', 'lightgray', 'lightgreen', 'lightgrey', 'lightpink',
  'lightsalmon', 'lightseagreen', 'lightskyblue', 'lightslategray', 'lightslategrey', 'lightsteelblue', 'lightyellow', 'lime', 'limegreen',
  'linen', 'magenta', 'maroon', 'mediumaquamarine', 'mediumblue', 'mediumorchid', 'mediumpurple', 'mediumseagreen', 'mediumslateblue',
  'mediumspringgreen', 'mediumturquoise', 'mediumvioletred', 'midnightblue', 'mintcream', 'mistyrose', 'moccasin', 'navajowhite', 'navy',
  'oldlace', 'olive', 'olivedrab', 'orange', 'orangered', 'orchid', 'palegoldenrod', 'palegreen', 'paleturquoise', 'palevioletred', 'papayawhip',
  'peachpuff', 'peru', 'pink', 'plum', 'powderblue', 'purple', 'rebeccapurple', 'red', 'rosybrown', 'royalblue', 'saddlebrown', 'salmon',
  'sandybrown', 'seagreen', 'seashell', 'sienna', 'silver', 'skyblue', 'slateblue', 'slategray', 'slategrey', 'snow', 'springgreen', 'steelblue',
  'tan', 'teal', 'thistle', 'tomato', 'turquoise', 'violet', 'wheat', 'white', 'whitesmoke', 'yellow', 'yellowgreen']
const NAMES = NAMED.join('|')

export const RULES = [
  { id: 'hex', re: /(^|[^\w&/$-])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])/ },
  { id: 'color-function', re: /\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(\s*[\d.]/i },
  { id: 'color-function', re: /\bcolor\(\s*(?:srgb|display-p3|a98-rgb|prophoto-rgb|rec2020|xyz)/i },
  { id: 'three-color', re: /\b0x[0-9a-fA-F]{6}\b/ },
  { id: 'named-css', re: new RegExp(`(?:^|[;{\\s])(?:[a-z-]*color|background|fill|stroke|border(?:-[a-z]+)?|outline|caret-color|stop-color|mask(?:-image)?)\\s*:\\s*[^;]*\\b(?:${NAMES})\\b(?![\\w-])`, 'i'), css: true },
  { id: 'named-js', re: new RegExp(`(?:color|background|fill|stroke|stopColor|borderColor|caretColor|outlineColor)\\s*[:=]\\s*['"\`](?:${NAMES})['"\`]`, 'i') },
  { id: 'named-attr', re: new RegExp(`\\b(?:fill|stroke|stopColor|color)=["'](?:${NAMES})["']`, 'i') }
]

/** color-mix() may only mix kit settings with each other or with transparent. */
function badMix(line) {
  const out = []
  const re = /color-mix\(([^()]*(?:\([^()]*\)[^()]*)*)\)/gi
  let m
  while ((m = re.exec(line))) {
    const args = m[1].replace(/\$\{[^}]*\}/g, '').replace(/var\(--k-[\w-]+\)/g, '').replace(/in\s+[a-z0-9-]+/gi, '')
      .replace(/transparent|currentcolor/gi, '').replace(/[\d.]+%/g, '')
    if (/[#(]|\b[a-z]{3,}\b/i.test(args.replace(/[\s,]/g, ' ').trim())) out.push(m[0])
  }
  return out
}

function walk(p, out) {
  const st = statSync(p)
  if (st.isDirectory()) { for (const n of readdirSync(p)) if (!SKIP.has(n)) walk(join(p, n), out) }
  else if (EXT.has(extname(p)) && !/\.test\.mjs$|\.e2e\.mjs$/.test(p)) out.push(p)
  return out
}

/** [{ file, line, rule, text }] for every hard-coded color under the given paths. */
export function checkColors(paths) {
  const found = []
  for (const file of paths.flatMap((p) => walk(p, []))) {
    const css = extname(file) === '.css'
    readFileSync(file, 'utf8').split(/\r?\n/).forEach((text, i) => {
      if (/color-lint:\s*allow/.test(text)) return
      if (!css && /^\s*(\*|\/\*|\/\/)/.test(text)) return            // a comment line
      const code = (css ? text.replace(/\/\*.*?\*\//g, '') : text.replace(/\/\*.*?\*\//g, '').replace(/(^|[^:])\/\/.*$/, '$1'))
      const named = code.replace(/var\(--[\w-]+\)/g, 'var()')   // a setting's name is not a color
      for (const r of RULES) {
        if (r.css && !css) continue
        if (r.re.test(r.id.startsWith('named') ? named : code)) found.push({ file, line: i + 1, rule: r.id, text: text.trim().slice(0, 160) })
      }
      for (const mix of badMix(code)) found.push({ file, line: i + 1, rule: 'color-mix', text: mix.slice(0, 160) })
    })
  }
  return found
}

const isMain = process.argv[1] && fileURLToPath(import.meta.url).toLowerCase() === process.argv[1].toLowerCase()
if (isMain) {
  const here = dirname(fileURLToPath(import.meta.url))
  const args = process.argv.slice(2)
  const targets = args.length ? args : [join(here, '..', 'src', 'shell'), join(here, '..', 'src', 'hud'), join(here, '..', 'index.html')]
  const found = checkColors(targets)
  for (const f of found) console.log(`${relative(process.cwd(), f.file)}:${f.line}  ${f.rule}\n    ${f.text}`)
  console.log(found.length ? `\n${found.length} hard-coded color(s): use a kit setting (tokens.css).` : 'no hard-coded colors: every color is a kit setting')
  process.exit(found.length ? 1 : 0)
}
