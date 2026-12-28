// The Kalmex interface kit (packages/kalmex-ui, session S02) for this app: ONE place that reaches into
// the package, so screens import kit parts from here and a later switch to the "@kalmex/ui" package
// name changes only this file. The kit's settings and parts styles (tokens.css, kit.css) are loaded
// once in main.jsx.
import { useCallback, useRef } from 'react'
import { frame, frameAll, unframe } from '../../../packages/kalmex-ui/src/js/frame.js'

export {
  Data, Button, IconButton, Chip, Dot, useOverlayFocus, Field, Label, Title, Text, Lead, Note, Hint, Meta, Row,
  Page, Section, Stack, Cluster, Bar, Grid, List, Foot, Panel, Window, Menu, MenuItem, MenuFold, Table, TableRow, SectionHead, FormRow, KeyValue,
} from '../../../packages/kalmex-ui/src/react/parts.jsx'
export { QuietButton, WindowFoot, Picks, Pick, Segments, Segment } from '../../../packages/kalmex-ui/src/react/SmallWindow.jsx'
export { frame as frameKitPart, unframe as unframeKitPart }
// the stage's moving waves, for a screen that takes over the whole page (the please-update screen)
export { StageBackground } from '../../../packages/kalmex-ui/src/react/StageBackground.jsx'

// The edge light of the kit parts inside one screen. The app does not mount the whole kit (its
// settings module would also take over every other animation and size on the page), so a screen
// built from kit parts puts this ref on its root: every ".k" part inside is framed now and when it
// appears later, and released when the screen goes away.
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
export { PAGE, documentFaces, layoutDocument, paintPage } from '../../../packages/kalmex-ui/src/js/documentPages.js'
export { markdownBlocks, inlinePlain } from '../../../packages/kalmex-ui/src/js/markdown.js'
