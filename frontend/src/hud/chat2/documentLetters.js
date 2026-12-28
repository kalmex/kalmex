// Where each letter of a laid-out document is painted: the browser itself says it, since a line can hold bold words, links
// and words of both directions. The painter puts the pieces of a line there, and the PDF its words and its link areas.
import { fromRight } from '../../lib/kit.js'

const LEFT = '\u202D', RIGHT = '\u202E', END = '\u202C'      // the signs that hold a piece in the direction it stands in

/** The letters of a line in the order of the text: { text, at, x, width, part }, x from the line's left edge, scaled to
 *  the width the line has on the canvas. */
function lettersOf(op, parts, host, width) {
  const line = host.appendChild(document.createElement('div'))
  line.style.direction = op.rtl ? 'rtl' : 'ltr'
  line.style.width = 'max-content'
  const nodes = parts.map((part) => {
    const span = line.appendChild(document.createElement('span'))
    span.style.font = part.font
    return span.appendChild(document.createTextNode(op.text.slice(part.from, part.to)))
  })
  const box = line.getBoundingClientRect()
  const scale = box.width ? width / box.width : 1
  const range = document.createRange()
  const out = parts.flatMap((part, i) => {
    // a list's mark is one letter: painted ".1" in a Hebrew list, copied "1."
    const segments = op.mark ? [{ segment: op.text, index: 0 }] : new Intl.Segmenter(undefined, { granularity: 'grapheme' }).segment(nodes[i].data)
    return Array.from(segments, ({ segment, index }) => {
      range.setStart(nodes[i], index)
      range.setEnd(nodes[i], index + segment.length)
      const r = range.getBoundingClientRect()
      return { text: segment, at: part.from + index, x: (r.left - box.left) * scale, width: r.width * scale, part }
    })
  })
  line.remove()
  return out.filter((l) => l.width)
}

/** The pieces a line is painted in: a new one where the font or the link changes, and where the next letter does not stand
 *  beside the last one in the same direction. */
function piecesOf(op, letters) {
  const pieces = []
  letters.forEach((l, i) => {
    const before = letters[i - 1], piece = pieces.at(-1)
    const rtl = before ? l.x < before.x : letters[1] ? letters[1].x < l.x : !!op.rtl
    const beside = before && Math.abs(rtl ? l.x + l.width - before.x : before.x + before.width - l.x) < 1
    if (piece && piece.part === l.part && beside && (piece.rtl === rtl || piece.letters.length === 1)) { piece.letters.push(l); piece.rtl = rtl }
    else pieces.push({ part: l.part, rtl, letters: [l] })
  })
  return pieces.map(({ part, rtl, letters: its }) => ({ font: part.font, rtl, ...(part.href ? { href: part.href } : {}),
    x: op.x + Math.min(...its.map((l) => l.x)), text: (rtl ? RIGHT : LEFT) + its.map((l) => l.text).join('') + END }))
}

/** Gives every line of text its letters, from left to right as painted, the pieces to paint when it has more than one
 *  part, and its links: { href, x, width }. A PDF holds Hebrew and Arabic words as they stand, from their last letter to
 *  their first, and a reader turns them round (a letter's marks with it) when it copies them. measure(text, font) -> width. */
export function placeLetters(pages, measure) {
  const host = document.body.appendChild(document.createElement('div'))
  host.style.cssText = 'all: initial; position: fixed; inset: 0 auto auto 0; visibility: hidden; white-space: pre'
  try {
    for (const op of pages.flatMap((page) => page.ops)) {
      if (op.type !== 'text' || !op.text) continue
      const parts = op.parts || [{ from: 0, to: op.text.length, font: op.font }]
      const letters = lettersOf(op, parts, host, parts.reduce((sum, p) => sum + measure(op.text.slice(p.from, p.to), p.font), 0))
      if (parts.length > 1 || parts[0].href) op.pieces = piecesOf(op, letters)
      op.links = parts.filter((p) => p.href).map((p) => {
        const its = letters.filter((l) => l.part === p)
        const left = Math.min(...its.map((l) => l.x))
        return { href: p.href, x: op.x + left, width: Math.max(...its.map((l) => l.x + l.width)) - left }
      })
      op.letters = letters.map((l) => ({ ...l, text: fromRight(l.text) ? [...l.text].reverse().join('') : l.text })).sort((a, b) => a.x - b.x)
    }
  } finally { host.remove() }
}
