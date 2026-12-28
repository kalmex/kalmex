import React from 'react'
import { Data } from './parts.jsx'
import { DocumentLink } from './DocumentParts.jsx'
import { sourceLabels, sourceName } from '../js/sourceLinks.js'
import { inlineTokens, listFromRight, markdownBlocks, markdownSources } from '../js/markdown.js'

const Names = React.createContext(null)

// A chat answer can span many separately rendered paragraphs, tables and lists.
export function SourceNames({ text, children }) {
  const names = React.useMemo(() => sourceLabels(markdownSources(text)), [text])
  return <Names.Provider value={names}>{children}</Names.Provider>
}

function SourceLink({ href, words }) {
  const names = React.useContext(Names)
  if (words) return <>{inlineMarkdown(words)} (<DocumentLink href={href}>{sourceName(href)}</DocumentLink>)</>
  return <DocumentLink href={href}>{names?.get(href) || sourceName(href)}</DocumentLink>
}

/** Words of a text that a screen draws with a part of its own: { pattern (global), draw(word, key) }. */
export const WordSpots = React.createContext(null)
function Words({ text }) {
  const spots = React.useContext(WordSpots)
  const out = []
  let last = 0
  for (const m of spots ? text.matchAll(spots.pattern) : []) {
    out.push(text.slice(last, m.index), spots.draw(m[0], m.index))
    last = m.index + m[0].length
  }
  return out.length ? <>{out}{text.slice(last)}</> : text
}

/** Light markdown in kit parts (feature 2.4: the phone chat shows the agent's replies as the HUD does): bold,
 *  italics, code, links; headings, quotes, short lists and paragraphs. Longer lists and tables are their own cards. */
export function inlineMarkdown(str) {
  return inlineTokens(str).map((t, k) => {
    if (t.type === 'strongEm') return <strong key={k}><em>{inlineMarkdown(t.text)}</em></strong>
    if (t.type === 'strong') return <strong key={k}>{inlineMarkdown(t.text)}</strong>
    if (t.type === 'em') return <em key={k}>{inlineMarkdown(t.text)}</em>
    if (t.type === 'code') return <code key={k} data-k-inner="code">{t.text}</code>
    if (t.type === 'link') return <SourceLink key={k} href={t.href} words={t.words} />
    return t.text.includes('[') ? <Words key={k} text={t.text} /> : t.text
  })
}

// S28 - CHAT-EXCHANGE-WINDOW fix 2: a block the kit may draw with a look of its own inside an exchange window (a code
// block, a quote, a table) says so by `data-k-inner` (its role); the chat's browser test reads the role, never a class.
// of: whose text it is ("model" for an answer, "person" for a person's own words): the text is drawn through Data
// dir: the direction of the whole answer this text is a part of; without it the text finds its own. Each paragraph
// finds its own either way (kit.css); a list goes from right to left only when all of it does.
export function Markdown({ text, of, rules = {}, skipTitle = false, headingOffset = 0, dir }) {
  let skipped = false
  return <Data of={of} block part="k-markdown" {...(dir ? { dir } : {})}>{markdownBlocks(text, rules).map((b, i) => {
    if (b.type === 'heading') {
      if (skipTitle && !skipped) { skipped = true; return null }
      const Tag = `h${Math.max(skipTitle ? 2 : 1, Math.min(3, b.level + headingOffset))}`
      return <Tag key={i}>{inlineMarkdown(b.text)}</Tag>
    }
    if (b.type === 'rule') return <hr key={i} />
    if (b.type === 'code') return <pre key={i} data-k-inner="code"><code>{b.text}</code></pre>
    if (b.type === 'quote') return <blockquote key={i} data-k-inner="quote">{inlineMarkdown(b.text)}</blockquote>
    if (b.type === 'list') {
      const Tag = b.ordered ? 'ol' : 'ul'
      return <Tag key={i} dir={listFromRight(b.items) ? 'rtl' : undefined} start={b.ordered ? b.start : undefined}>{b.items.map((v, j) => <li key={j}>{inlineMarkdown(v)}</li>)}</Tag>
    }
    if (b.type === 'table') return <div className="k-markdown__table" key={i} tabIndex={0} role="region" aria-label={b.head.join(', ')} data-k-inner="table">
      <table><thead><tr>{b.head.map((v,j) => <th scope="col" key={j} style={{ textAlign: b.align[j] }}>{inlineMarkdown(v)}</th>)}</tr></thead>
      <tbody>{b.rows.map((row,j) => <tr key={j}>{b.head.map((_,k) => <td key={k} style={{ textAlign: b.align[k] }}>{inlineMarkdown(row[k] || '')}</td>)}</tr>)}</tbody></table>
    </div>
    return <p key={i}>{inlineMarkdown(b.text)}</p>
  })}</Data>
}
