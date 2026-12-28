// The documents of an answer: pure rules the document cards and their tests share.
import { inlinePlain, markdownBlocks } from '../../../../packages/kalmex-ui/src/js/markdown.js'

/** Whether a later message of the chat shows this saved document too (a report: under its question and with its end). It stands there only. */
export function shownLater(output, rid, { outputs, order }) {
  return !!output.result_id && Object.values(outputs).some(o => o.result_id === output.result_id && order.indexOf(o.requestId) > order.indexOf(rid))
}

export const plain = (text) => String(text || '').replace(/\s+/g, ' ').trim()

/** The answer's words still to draw above its document card. A work's report is saved as its result and is the answer's
 *  own text, with what Kalmex added after it (the truth check's line, a note): the card stands for the report, so only
 *  what follows it is drawn, and the report is never drawn twice. An answer that is not the saved text (a work that
 *  made a separate document) keeps all its words. null while the document is read (nothing is drawn and then hidden). */
export function answerAfterDocument(read, answer) {
  const text = String(answer?.text || '')
  if (read.state === 'loading') return null
  const doc = read.state === 'open' ? plain(read.value?.answer) : ''
  if (!doc || !plain(text).startsWith(doc)) return text
  // cut the answer's own text after as many letters (not spaces) as the document holds
  let left = doc.replace(/\s/g, '').length
  let at = 0
  while (at < text.length && left > 0) {
    if (!/\s/.test(text[at])) left -= 1
    at += 1
  }
  return text.slice(at)
}

/** The first lines of a document: its blocks after its title, as plain text (the card shows three lines of them). */
export function firstLines(text, title = '') {
  const blocks = markdownBlocks(text)
  const lines = []
  for (const [i, b] of blocks.entries()) {
    if (b.type === 'heading' && (i === 0 || plain(inlinePlain(b.text)) === plain(title))) continue
    if (b.type === 'table') lines.push([b.head, ...b.rows].map(r => r.map(inlinePlain).join(', ')).join('\n'))
    else if (b.type === 'list') lines.push(b.items.map(inlinePlain).join('\n'))
    else if (b.type !== 'rule') lines.push(inlinePlain(b.text))
    if (lines.length >= 3) break
  }
  return lines.join('\n')
}

