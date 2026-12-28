// The snap-grid window manager for React. Children are <Window> parts, each with a stable id (and key).
// Drag, resize, keyboard moves, auto-arrange, saving per person, reset and phone stacking come from
// src/js/deck.js; React renders the windows and the kit places them.
import React, { useEffect, useImperativeHandle, useMemo, useRef, forwardRef } from "react";
import { createDeck } from "../js/index.js";
import { DeckContext } from "./parts.jsx";
import { useKalmexT } from "./KalmexProvider.jsx";

/**
 * props: layout [{ id, x, y, w, h }] (the default), screen, person, storage,
 *        onOpen(id, el), onChange(layout), onSaved(layout), onReset(layout)
 * ref: { reset(), layout, setLayout(next), refresh(), open(id) }
 */
export const Deck = forwardRef(function Deck({ layout, screen = "home", person = "anon", storage, onOpen, onChange, onSaved, onReset, children }, ref) {
  const box = useRef(null);
  const ctl = useRef(null);
  const t = useKalmexT();
  const cb = useRef({});
  cb.current = { onOpen, onChange, onSaved, onReset };
  const layoutKey = JSON.stringify(layout || []);

  useEffect(() => {
    const d = createDeck(box.current, {
      layout: JSON.parse(layoutKey), screen, person, storage, t, clicks: false,
      onChange: (l) => cb.current.onChange && cb.current.onChange(l),
      onSaved: (l) => cb.current.onSaved && cb.current.onSaved(l),
      onReset: (l) => cb.current.onReset && cb.current.onReset(l)
    });
    ctl.current = d;
    return () => { d.destroy(); ctl.current = null; };
  }, [layoutKey, screen, person, storage, t]);

  // windows added or removed by React: measure again
  useEffect(() => { if (ctl.current) ctl.current.refresh(); });

  useImperativeHandle(ref, () => ({
    reset: () => ctl.current && ctl.current.reset(),
    get layout() { return ctl.current ? ctl.current.layout : []; },
    setLayout: (next) => ctl.current && ctl.current.setLayout(next),
    refresh: () => ctl.current && ctl.current.refresh(),
    open: (id) => ctl.current && ctl.current.open(id)
  }), []);

  const ctx = useMemo(() => ({ onOpen: (id, el) => cb.current.onOpen && cb.current.onOpen(id, el) }), []);
  return (
    <DeckContext.Provider value={ctx}>
      <div ref={box}>{children}</div>
    </DeckContext.Provider>
  );
});
