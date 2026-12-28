// Split a reply into Markdown text, tables and lists for its exchange window.
const TABLE_ROW = /^\s*\|.*\|\s*$/
const TABLE_RULE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/
const LIST_DETAIL = /^(?: {3,}|\t)(\S.*)$/
const LIST_ITEM = /^\s*(?:[-*]|\d+[.)])\s+(.*)$/

// an amount typed inside figure braces ("{{8377.15}}", "{{\u20aa40}}"): the server refuses it (figures.py _OPENS,
// remark 93); should one ever arrive, the screen never shows the braces: it shows the not-found words instead
const TYPED_FIGURE = /\{\{\s*[-+\u2212]?[^\w\s{}]{0,3}\s?\d[^{}\n]{0,80}\}\}/g

/** The reply's words with any amount typed inside figure braces replaced by `missing`. */
export function withoutTypedFigures(text, missing) {
  return String(text || '').replace(TYPED_FIGURE, missing)
}

function cells(line) {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim())
}

/** The reply's words split into blocks: answer text, tables, and lists of three or more items. */
export function replyBlocks(text) {
  const lines = String(text || '').split('\n')
  const blocks = []
  let words = []
  const flush = () => {
    const joined = words.join('\n').replace(/^\n+|\n+$/g, '')
    if (joined.trim()) blocks.push({ type: 'answer', text: joined })
    words = []
  }
  for (let i = 0; i < lines.length; i++) {
    if (TABLE_ROW.test(lines[i]) && i + 1 < lines.length && TABLE_RULE.test(lines[i + 1])) {
      const head = cells(lines[i])
      const rows = []
      let j = i + 2
      while (j < lines.length && TABLE_ROW.test(lines[j])) { rows.push(cells(lines[j])); j++ }
      flush()
      blocks.push({ type: 'table', head, rows: rows.map(r => head.map((_, k) => r[k] || '')) })
      i = j - 1
      continue
    }
    if (LIST_ITEM.test(lines[i])) {
      let j = i
      const items = []
      const start = /^\s*(\d+)/.exec(lines[i])
      while (j < lines.length && LIST_ITEM.test(lines[j]) && /^\s*\d/.test(lines[j]) === !!start) {
        const item = [lines[j].match(LIST_ITEM)[1]]
        j++
        while (j < lines.length && !LIST_ITEM.test(lines[j])) {
          const detail = LIST_DETAIL.exec(lines[j])
          if (!detail) break
          item.push(detail[1])
          j++
        }
        items.push(item.join('\n'))
      }
      if (items.length >= 3) {
        flush()
        blocks.push({ type: 'list', ordered: !!start, start: start ? Number(start[1]) : undefined, items })
        i = j - 1
        continue
      }
    }
    words.push(lines[i])
  }
  flush()
  return blocks
}
