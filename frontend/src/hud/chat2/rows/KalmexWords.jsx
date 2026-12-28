// Kalmex's words inside its exchange window (S28 - CHAT-EXCHANGE-WINDOW; before: chat screen slice 1, DESIGN Part 3
// "Kalmex's words"): the reply's blocks (answerBlocks.js) in plain document type, its text through the kit's Markdown
// (data-hud="msg-text"), its tables and lists drawn as a table and a list of the document, with no frame of their own
// (the window is the one frame). The writing caret is CSS on [data-writing] (hud/chat/chat.css). The first letter of the
// answer says from which side it reads; each paragraph finds its own side, the lists stand where the answer does (kit.css).
import { useTranslation } from 'react-i18next'
import { SourceNames, Markdown, fromRight } from '../../../lib/kit.js'
import { ListBody, TableBody } from '../../chat/cards/CardParts.jsx'
import { replyBlocks, withoutTypedFigures } from '../answerBlocks.js'

export const TEXT_STYLE = { fontSize: 'var(--k-exchange-size)', lineHeight: '1.75', fontFamily: "'Inter', sans-serif", fontWeight: 400,
  color: 'var(--k-exchange-text)', userSelect: 'text', cursor: 'text' }

/** The room of one line of Kalmex's words, unseen (the reply slot of the Checking line: the first words take exactly
 *  its place). end: the line's control (Stop), always at the far edge, so it never moves with the words.*/
export function OneLine({ children, end = null }) {
  return (
    <div style={{ position: 'relative' }}>
      <div aria-hidden="true" style={{ visibility: 'hidden', display: 'flex', flexDirection: 'column' }}>
        <div style={TEXT_STYLE}><Markdown text="x" of="model" /></div>
      </div>
      <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', gap: 8 }}>{children}
        {end ? <div style={{ marginInlineStart: 'auto', display: 'flex', flex: 'none' }}>{end}</div> : null}</div>
    </div>
  )
}

/** The words of a reply as its blocks; `writing`: the caret after the last words while they are written. While words
 *  are written they stay one text block (a table half written is not drawn as a table yet). */
export function KalmexWords({ text, testid, writing = false }) {
  const { t } = useTranslation()
  text = withoutTypedFigures(text, t('hud.chat2.figureMissing'))
  const blocks = writing ? [{ type: 'answer', text: String(text || '') }] : replyBlocks(text)
  const dir = fromRight(text) ? 'rtl' : 'ltr'
  const lastText = blocks.map(b => b.type).lastIndexOf('answer')
  return (
    <SourceNames text={text}>
      <div data-testid={testid} dir={dir} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--k-gap-row)', minWidth: 0 }}>
        {blocks.map((block, i) => {
          if (block.type === 'table') return <div key={i} data-hud="msg-table" className="hud-kit"><TableBody card={block} /></div>
          if (block.type === 'list') return <div key={i} data-hud="msg-list" className="hud-kit" style={TEXT_STYLE}><ListBody card={block} dir={dir} /></div>
          return (
            <div key={i} data-hud="msg-text" data-writing={writing && i === lastText ? '' : undefined}
              style={TEXT_STYLE}>
              <Markdown text={block.text} of="model" dir={dir} />
            </div>
          )
        })}
      </div>
    </SourceNames>
  )
}
