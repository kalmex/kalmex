// Parts of the interface kit (packages/kalmex-ui) by their files, for the chat, the history and the please-update screen;
// the other screens import "@kalmex/ui/react". Both are the same files (kit-alias.mjs). The kit's styles (tokens.css,
// kit.css) are loaded once in main.jsx.
import { useCallback, useRef } from 'react'
import { frameAll, unframe } from '../../../packages/kalmex-ui/src/js/frame.js'

export {
  Data, Button, IconButton, Chip, Dot, useOverlayFocus, Field, Label, Title, Text, Lead, Note, Hint, Meta,
  Page, Section, Stack, Cluster, Bar, List, Panel, Window, Menu, MenuItem, Table, TableRow, KeyValue,
} from '../../../packages/kalmex-ui/src/react/parts.jsx'
export { QuietButton, Segments, Segment } from '../../../packages/kalmex-ui/src/react/SmallWindow.jsx'
// the stage's moving waves, for a screen that takes over the whole page (the please-update screen)
export { StageBackground } from '../../../packages/kalmex-ui/src/react/StageBackground.jsx'

// The edge light of the kit parts inside one screen that may stand without KalmexProvider (the please-update screen does).
// The screen puts this ref on its root: every ".k" part inside is framed now and when it appears later, and released when
// the screen goes away.
export function useKitFrames() {
  const stop = useRef(null)
  return useCallback(node => {
    stop.current?.()
    stop.current = null
    if (!node || typeof node.querySelectorAll !== 'function') return
    const framed = new Set()
    const scan = () => {
      for (const el of framed) if (!el.isConnected) { unframe(el); framed.delete(el) }
      const parts = node.matches?.('.k') ? [node, ...node.querySelectorAll('.k')] : node.querySelectorAll('.k')
      const fresh = [...parts].filter(el => !framed.has(el))
      fresh.forEach(el => framed.add(el))
      try { frameAll(fresh) } catch { /* unframed part still works */ }
    }
    scan()
    const watcher = typeof MutationObserver === 'function' ? new MutationObserver(scan) : null
    watcher?.observe(node, { childList: true, subtree: true })
    stop.current = () => { watcher?.disconnect(); framed.forEach(el => unframe(el)); framed.clear() }
  }, [])
}

export { Markdown, SourceNames, WordSpots, inlineMarkdown } from '../../../packages/kalmex-ui/src/react/Markdown.jsx'

export { ListLink, Document, DocumentLink, HistoryNav } from '../../../packages/kalmex-ui/src/react/DocumentParts.jsx'

// one exchange of a conversation and a document laid out for PDF and JPG
export { Exchange, ExchangeLine, ExchangePart, ExchangeSteps, DocCard } from '../../../packages/kalmex-ui/src/react/Exchange.jsx'
export { fromRight, listFromRight } from '../../../packages/kalmex-ui/src/js/markdown.js'
export { documentFaces, layoutDocument, paintPage } from '../../../packages/kalmex-ui/src/js/documentPages.js'
