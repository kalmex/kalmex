import { captionWords, cleanSourceHref, sourceName } from './sourceLinks.js'
const INLINE = /(\*\*\*([^*]+)\*\*\*|\*\*([^*]+)\*\*|__([^_]+)__|\*([^*\n]+)\*|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/(?:[^\s()]|\([^()\s]*\))+?)(?:\s+["'][^"']*["'])?\)|https?:\/\/[^\s<>"']+)/g
const bullet = /^\s*([-*+•]\s+|\d+[.)]\s+)(.*)$/
const cells = s => s.trim().replace(/^\||\|$/g, '').split('|').map(v => v.trim())
const separator = s => cells(s).every(v => /^:?-{3,}:?$/.test(v))

/** Whether a text reads from right to left: its first letter says it, as `dir="auto"` does on the screen. */
export const fromRight = (text) => /^\P{L}*[\p{Script=Hebrew}\p{Script=Arabic}\p{Script=Syriac}\p{Script=Thaana}\p{Script=Nko}]/u.test(String(text || ''))
/** Whether a whole list does: each of its items, and more than one. One Hebrew subject among English ones keeps its place in the list. */
export const listFromRight = (items) => items.length > 1 && items.every(fromRight)

// Parse only text structure. HTML is never interpreted or passed to an HTML sink.
export function markdownBlocks(text, { sentenceEnds = '.!?' } = {}) {
  const input = String(text || '').replace(/\r\n?/g, '\n').split('\n')
  const lines = []
  let fence = false
  for (const line of input) {
    if (/^\s*```/.test(line)) fence = !fence
    if (fence || /^\s*```/.test(line)) { lines.push(line); continue }
    // Repair flattened list items only after sentence punctuation, not prose hyphens.
    lines.push(...line.split(/(`[^`]*`|\[[^\]]*\]\([^)]*\))/g).map((part, index) => index % 2 ? part : part.replace(/(\S)\s+-\s+/g, (match, last) => sentenceEnds.includes(last) ? `${last}\n- ` : match)).join('').split('\n'))
  }
  const blocks = []
  for (let i = 0; i < lines.length;) {
    const line = lines[i].trim()
    if (!line) { i++; continue }
    if (line.startsWith('```')) {
      const content = []; i++
      while (i < lines.length && !lines[i].trim().startsWith('```')) content.push(lines[i++])
      i++; blocks.push({ type: 'code', text: content.join('\n') }); continue
    }
    if (/^[-*_]{3,}$/.test(line) || /^([-*_])(?:\s*\1){2,}\s*$/.test(line)) { blocks.push({ type: 'rule' }); i++; continue }
    const heading = line.match(/^(#{1,6})\s+(.+?)(?:\s+#+)?$/)
    if (heading) { blocks.push({ type: 'heading', level: Math.min(3, heading[1].length), text: heading[2] }); i++; continue }
    if (line.includes('|') && i + 1 < lines.length && separator(lines[i + 1])) {
      const head = cells(line), align = cells(lines[++i]).map(v => v.endsWith(':') ? (v.startsWith(':') ? 'center' : 'end') : 'start')
      const rows = []; i++
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) rows.push(cells(lines[i++]))
      blocks.push({ type: 'table', head, align, rows }); continue
    }
    const item = line.match(bullet)
    if (item) {
      const ordered = /^\d/.test(item[1]), items = []
      while (i < lines.length) {
        const next = lines[i].match(bullet)
        if (!next || /^\d/.test(next[1]) !== ordered) break
        items.push(next[2]); i++
      }
      blocks.push({ type: 'list', ordered, start: ordered ? parseInt(item[1]) : undefined, items }); continue
    }
    if (line.startsWith('>')) {
      const content = []
      while (i < lines.length && lines[i].trim().startsWith('>')) content.push(lines[i++].trim().replace(/^>\s?/, ''))
      blocks.push({ type: 'quote', text: content.join('\n') }); continue
    }
    const previous = blocks.at(-1)
    if (previous?.type === 'paragraph' && i > 0 && lines[i - 1].trim()) previous.text += `\n${line}`
    else blocks.push({ type: 'paragraph', text: line })
    i++
  }
  return blocks
}

export function markdownPlain(text) {
  const words = markdownBlocks(text).map(b => b.type === 'list' ? b.items.join(' ') : b.type === 'table' ? [b.head, ...b.rows].flat().join(' ') : b.text).join(' ')
  return inlinePlain(words)
}
/** The inline marks of a text, one level deep: { type: 'text' | 'strong' | 'em' | 'strongEm' | 'code', text } and, for a
 *  link, { type: 'link', href, words }: words is what it says beside its site ('' when it only names the site). The one
 *  reading of inline markdown: the screen (Markdown.jsx), the paper (documentPages.js) and plain words all use it. */
export function inlineTokens(words) {
  const str = String(words || '')
  const out = []
  const say = text => { if (text) out.push({ type: 'text', text }) }
  let last = 0
  for (const m of str.matchAll(INLINE)) {
    say(str.slice(last, m.index))
    last = m.index + m[0].length
    if (m[2]) out.push({ type: 'strongEm', text: m[2] })
    else if (m[3] || m[4]) out.push({ type: 'strong', text: m[3] || m[4] })
    else if (m[5]) out.push({ type: 'em', text: m[5] })
    else if (m[6]) out.push({ type: 'code', text: m[6] })
    else {
      const href = m[8] || cleanSourceHref(m[0])
      if (!sourceName(href)) { say(m[7] || m[0]); continue }       // no address a browser can open: only its words
      out.push({ type: 'link', href, words: m[8] ? captionWords(m[7], href) : '' })
      if (!m[8]) say(m[0].slice(href.length))
    }
  }
  say(str.slice(last))
  return out
}

/** Inline markdown as one line of plain words, a link as the screen writes it (its words, then its site), and its parts
 *  from first to last letter: { text, parts: [{ from, to, strong, em, href }] }, href only on a link. */
export function inlineLine(words) {
  let line = ''
  const parts = []
  const add = (text, { strong = false, em = false, href } = {}) => {
    const more = text.replace(/\s+/g, ' ')
    const from = line.length, last = parts.at(-1)
    line += /(^| )$/.test(line) ? more.replace(/^ /, '') : more
    if (line.length === from) return
    if (last && !href && !last.href && last.strong === strong && last.em === em) last.to = line.length
    else parts.push({ from, to: line.length, strong, em, ...(href ? { href } : {}) })
  }
  const read = (str, look) => {
    for (const t of inlineTokens(str)) {
      if (t.type === 'text' || t.type === 'code') add(t.text, look)
      else if (t.type !== 'link') read(t.text, { strong: look.strong || t.type.startsWith('strong'), em: look.em || /em$/i.test(t.type) })
      else {
        if (t.words) { read(t.words, look); add(' (', look) }
        add(sourceName(t.href), { ...look, href: t.href })
        if (t.words) add(')', look)
      }
    }
  }
  read(words, { strong: false, em: false })
  const text = line.trimEnd()
  return { text, parts: parts.map((p) => ({ ...p, to: Math.min(p.to, text.length) })).filter((p) => p.to > p.from) }
}

/** Inline markdown as plain text. */
export const inlinePlain = words => inlineLine(words).text

export function markdownTitle(text, fallback) {
  const heading = markdownBlocks(text).find(b => b.type === 'heading')
  return heading ? inlinePlain(heading.text) : fallback
}
export function markdownSources(text) {
  return [...new Set((String(text || '').match(/https?:\/\/[^\s<>"']+/g) || []).map(cleanSourceHref))].filter(sourceName)
}
