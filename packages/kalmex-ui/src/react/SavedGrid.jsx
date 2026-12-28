import React, { forwardRef, useLayoutEffect, useRef, useState } from 'react';
import { passProps, IconButton, Title, useOverlayFocus } from './parts.jsx';
import { StageBackground } from './StageBackground.jsx';

/**
 * A full screen page with one sticky tool row: Back (when opened from another view), the title, the
 * screen's actions, and the X at the end corner (none on a page with nothing behind it). The tool row spans the page's side gutters.
 * It is the full screen frame: Kalmex's background behind it, and no band of another colour over it.
 */
export function DeckPage({ title, backLabel, closeLabel, onBack, onClose, actions, children }) {
  return <><StageBackground /><main className="k-page k-deck-page" data-testid="saved-deck">
    <header className="k-deck-tools" data-k-bar="" data-home={onBack || onClose ? undefined : ''}>
      {onBack && <IconButton label={backLabel} icon="back" onClick={onBack} data-k-back="" />}
      <Title as="h1">{title}</Title><div className="k-deck-actions">{actions}</div>
      {onClose && <IconButton label={closeLabel} icon="close" onClick={onClose} data-k-close="" data-testid="deck-close" />}
    </header>{children}
  </main></>;
}

/**
 * Windows opened over a full screen page (Businesses, Team, Settings ...): one centered column on a dimmed
 * ground, as wide as their forms need, never a narrow strip at the edge.
 */
export function WindowLayer({ children, ...rest }) {
  const self = useRef(null);
  useOverlayFocus(self);
  useLayoutEffect(() => {
    const el = self.current;
    if (!el) return undefined;
    const name = () => {
      const title = el.querySelector('.k-win')?.getAttribute('aria-labelledby');
      if (title && el.getAttribute('aria-labelledby') !== title) el.setAttribute('aria-labelledby', title);
    };
    name();
    const observer = new MutationObserver(name);
    observer.observe(el, { subtree: true, childList: true, attributes: true, attributeFilter: ['aria-labelledby'] });
    return () => observer.disconnect();
  }, []);
  return <div ref={self} className="k-layer" role="dialog" aria-modal="true" data-k-layer="" {...passProps(rest)}><div className="k-layer__col">{children}</div></div>;
}

/**
 * Saved geometry. The one size table of the cards (twelveFrom, column) says where it holds: twelve columns at the saved
 * places from a grid this wide (px) up; below it the cards flow in saved reading order into as many columns as fit at
 * least `column` px wide each (one on a phone), each card at its chosen height. A screen narrower than one such column
 * (a small phone) draws its one column of cards one unit taller each, so what fits at `column` px still fits. The grid
 * measures its own width, so a card is never drawn narrower than its size was measured at without that extra room. No
 * table (none given): the cards flow.
 * Visual treatment still comes from the kit's panels and tokens.
 */
export function SavedGrid({ widgets, render, twelveFrom, column }) {
  const self = useRef(null);
  const [mode, setMode] = useState('flow');
  useLayoutEffect(() => {
    const el = self.current;
    if (!el) return undefined;
    const check = () => setMode(twelveFrom > 0 && el.clientWidth >= twelveFrom ? 'twelve'
      : column > 0 && el.clientWidth < column ? 'narrow' : 'flow');
    check();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const watch = new ResizeObserver(check);
    watch.observe(el);
    return () => watch.disconnect();
  }, [twelveFrom, column]);
  const ordered = [...widgets].sort((a, b) => a.y - b.y || a.x - b.x || a.id.localeCompare(b.id));
  return <div ref={self} className="k-saved-grid" data-deck-grid="" data-flow={mode !== 'twelve' ? "" : undefined} data-narrow={mode === 'narrow' ? "" : undefined}
    style={column > 0 ? { '--deck-column': column + 'px' } : undefined}>
    {ordered.map(w => <div className="k-saved-cell" key={w.id} data-widget={w.id} data-kind={w.kind}
      style={{ '--deck-x': w.x + 1, '--deck-y': w.y + 1, '--deck-w': w.w, '--deck-h': w.h }}>
      {render(w)}
    </div>)}
  </div>;
}

/**
 * A saved card's body, one layout for every kind: the actions row (the source line, then the card's buttons) is laid
 * out first and always keeps its room; the content gets only the room left (it is clipped, never pushing the actions
 * out, so the screen measures it and moves rows into "+N more", then draws its figure smaller, until it fits). row: a
 * card one unit high, one line: the content and the source line beside the buttons. reason: why the card has no next
 * step (drawn after the content; on one line it may take two lines beside it). The ref is the content's box, which the
 * screen measures. figure: the step of the figure's size (0 the full size, 1 and 2 smaller). whole: the content still
 * does not fit after every step: a button at the content's end corner says it is shortened and opens all of it
 * ({ label, onOpen }); it sits over the content and takes no room of its own, so it never changes the fit.
 */
export const SavedCardBody = forwardRef(function SavedCardBody({ row, source, reason, actions, figure, whole, children, ...rest }, ref) {
  const sourceLine = source ? <p className="k-note k-card-source">{source}</p> : null;
  const why = reason ? <p className="k-note k-card-reason">{reason}</p> : null;
  const buttons = React.Children.toArray(actions).length > 0;
  return <div className={"k-card-body" + (row ? " k-card-body--row" : "")} data-card-cut={whole ? "" : undefined} {...passProps(rest)}>
    <div className="k-card-content" ref={ref} data-card-content="" data-figure-step={figure || undefined}>{children}{why}{row ? sourceLine : null}</div>
    {whole && <IconButton label={whole.label} title={whole.label} icon="more" onClick={whole.onOpen} data-card-whole="" />}
    {(row ? buttons : sourceLine || buttons) &&
      <div className="k-card-actions" data-card-actions="">{row ? null : sourceLine}{actions}</div>}
  </div>;
});
