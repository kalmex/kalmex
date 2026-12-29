// The kit's parts as React components. They render exactly the markup of src/js/parts.js and take
// no className or style: screens choose a part and a variant, never a look.
import React, { createContext, forwardRef, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ICON_BODY, iconClass, idPart, fire, watchSpark, CHIP_STATES, providerMark } from "../js/index.js";
import { useKalmexT } from "./KalmexProvider.jsx";
import { isKeyboardActivation, openedBy } from "./overlay-activation.js";
import { useEscapeFirst } from "./overlay-escape.js";

import { glassClass } from "../js/glass.js";

const PASS = new Set(["id", "hidden", "disabled", "name", "value", "form", "title", "autoFocus", "tabIndex", "role", "onFocus", "onBlur", "onPaste", "onKeyDown", "onPointerDown",
  // form behavior: what a field is for (password managers, phone keyboards), and what it accepts
  "autoComplete", "required", "inputMode", "enterKeyHint", "minLength", "maxLength", "pattern", "spellCheck", "autoCapitalize", "autoCorrect", "readOnly", "onInput"]);
function tabStops(root, selector = 'button, a[href], input, textarea, select, [tabindex]') {
  return [...root.querySelectorAll(selector)]
    .filter((el) => !el.disabled && el.tabIndex >= 0 && el.getClientRects().length &&
      getComputedStyle(el).visibility === "visible" && !el.closest("[inert]"));
}

// a control that takes typed text: focusing it raises a phone's on-screen keyboard
const typesText = (el) => !!el?.matches?.('input:not([type="button"], [type="submit"], [type="reset"], [type="checkbox"], [type="radio"], [type="range"], [type="color"], [type="file"]), textarea, [contenteditable]:not([contenteditable="false"])');

const foldEscapeTarget ='.k-menu__body, .k-menu__fold[aria-expanded="true"]';

// Modal overlays own focus until dismissed. Inert keeps covered controls out of keyboard and accessibility navigation.
export function useOverlayFocus(ref, enabled = true, { anchor, initialFocus, close } = {}) {
  // the control focused when the overlay first rendered: a field inside it with autoFocus takes the focus
  // before this hook's effect runs, and focus must still go back to the control that opened the overlay
  const opener = useRef(undefined);
  if (opener.current === undefined) opener.current = typeof document === "undefined" ? null : document.activeElement;
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || !enabled) return undefined;
    const now = document.activeElement;
    const previous = anchor || (now && now !== document.body && !el.contains(now) ? now : opener.current);
    const siblings = [];
    for (let branch = el; branch?.parentElement; branch = branch.parentElement) {
      siblings.push(...[...branch.parentElement.children].filter((n) => n !== branch));
      if (branch.parentElement === document.body) break;
    }
    const prior = siblings.map((n) => n.inert);
    siblings.forEach((n) => { n.inert = true; });
    const first = () => el.querySelector('[data-focus-first]') || tabStops(el)[0];
    // Anchored overlays enable this effect only after placement, so the panel can take the focus now.
    // The covered page is inert, so every opening moves the focus inside; the page body never holds it.
    // A keyboard, mouse or pen opening focuses the list as it would for typing (Search, else the current
    // row). A touch opening, or one with no recorded activation, never focuses a text field, which would
    // raise a phone's on-screen keyboard: the current row, else the panel itself.
    const frame = anchor ? null : requestAnimationFrame(() => first()?.focus());
    if (anchor) {
      const how = openedBy(anchor);
      const typing = how === "keyboard" || how === "mouse";
      const preferred = initialFocus?.(el, { typing });
      const target = preferred || (typing ? first() : null) || el;
      (typing || !typesText(target) ? target : el).focus({ preventScroll: true });
    }
    const tab = (e) => {
      if (e.key !== "Tab" || e.defaultPrevented || el.inert) return;
      const list = tabStops(el);
      if (list.length && document.activeElement !== (e.shiftKey ? list[0] : list.at(-1))) return;
      if (close?.current && (initialFocus || el.querySelector(":scope > .k-in > .k-menu"))) {
        // Restore the trigger before the browser continues its native Tab order.
        close.current();
      } else if (list.length) {
        e.preventDefault();
        (e.shiftKey ? list.at(-1) : list[0]).focus();
      }
    };
    el.addEventListener("keydown", tab);
    return () => {
      if (frame !== null) cancelAnimationFrame(frame);
      el.removeEventListener("keydown", tab);
      siblings.forEach((n, i) => { n.inert = prior[i]; });
      if (previous?.isConnected) previous.focus({ preventScroll: true });
    };
  }, [enabled, ref, anchor, initialFocus, close]);
}
/** Only behavior and accessibility props pass through; class names and styles never do. */
export function passProps(props) {
  const out = {};
  for (const k of Object.keys(props)) if (PASS.has(k) || k.startsWith("aria-") || k.startsWith("data-")) out[k] = props[k];
  return out;
}

/**
 * Someone's data on a screen: a person's own words, a model's answer, a chat's title, a business's name, figure or
 * chosen place. The one place the data marker of the visible-string check is written: tools/journeys/visible_lines.mjs
 * reads it on every rendered screen. of: "person" | "model" | "business"; a slot that holds data only sometimes passes its own `of`
 * (undefined: the text is drawn plain, and the visible-string check reads it as a line). block: the data is made of
 * blocks (a model's answer with its paragraphs and tables, a person's whole line), drawn in a block that finds its
 * own direction (dir="auto"; an inline isolate would hide the text from the direction of the line around it) and keeps
 * the look of the line it stands for (`style`, a block's only). part: the
 * class of the kit part that is itself the data's element (Markdown's block, a Window's title); kit parts only. dir: a block's
 * direction where the whole it is a part of has one.
 */
export function Data({ of, block, part, dir = "auto", children, ...rest }) {
  const Tag = block ? "div" : part ? "span" : "bdi";
  return <Tag className={part} style={block ? rest.style : undefined} data-line-data={of || undefined} dir={block ? dir : undefined} {...passProps(rest)}>{children}</Tag>;
}

export function Icon({ name }) {
  if (!ICON_BODY[name]) return null;
  return (
    <svg className={iconClass(name)} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"
      aria-hidden="true" focusable="false" dangerouslySetInnerHTML={{ __html: ICON_BODY[name] }} />
  );
}

/** A provider's mark next to its name (AI keys, Connections, AI models): a 20px tile, decorative only
 *  (aria-hidden: screen readers read the name beside it). provider: a key of PROVIDER_MARKS. */
export function ProviderMark({ provider }) {
  const m = providerMark(provider);
  return (
    <span className="k-mark" aria-hidden="true" data-provider={String(provider || "").toLowerCase()}>
      {m.svg ? <svg className="k-mark__logo" viewBox="0 0 24 24" fill="currentColor" focusable="false" dangerouslySetInnerHTML={{ __html: m.svg }} />
        : m.icon && ICON_BODY[m.icon] ? <Icon name={m.icon} /> : (m.letter || String(provider || "?").replace(/[^a-z0-9]/gi, "").slice(0, 1).toUpperCase() || "?")}
    </span>
  );
}

/** A name with its provider's mark before it, on one line (a table cell, a section title). */
export function ProviderName({ provider, children }) {
  return <span className="k-markname"><ProviderMark provider={provider} /><span className="k-markname__text">{children}</span></span>;
}

// The same Button handles every action inside an exchange, including
// actions nested in confirmations, work, document and receipt components.
export const ExchangeArea = createContext(null);

/**
 * A button. variant: "main" (the one gold action on a screen) | "secondary" | "ghost" | "link" (small words with no frame,
 * for what only shows more of what is there, like Details).
 * A click shows a brief press and runs the action at once; the button never hides (vanish is accepted and ignored).
 * pressed: true/false makes it a toggle. compact: the height of the kit's icon buttons (a corner control).
 * flat: one hairline instead of the edge light, for a quiet control or a part that repeats many times on a screen.
 */
export const Button = forwardRef(function Button({ variant = "secondary", icon, pressed, vanish, compact, flat, type = "button", onClick, children, ...rest }, ref) {
  const own = useRef(null);
  const answer = useContext(ExchangeArea) === "body";
  // Only framed buttons need the kit's SVG layers and resize observers.
  const cls = [answer || flat || variant === "picture" ? "k-flat" : "k", "k-btn"];
  if (flat && !answer) cls.push("k-flat--line");
  if (answer) cls.push("k-btn--answer");
  if (compact) cls.push("k-btn--compact");
  if (!answer && variant === "main") cls.push("k-btn--main");
  if (!answer && (variant === "ghost" || variant === "picture")) cls.push("k-btn--ghost");
  // every press shows the kit's brief pressed look; the button stays visible (no vanish any more)
  const doesVanish = true;
  const setRef = (n) => { own.current = n; if (typeof ref === "function") ref(n); else if (ref) ref.current = n; };
  const handle = (e) => {
    if (!onClick) return;
    if (doesVanish && own.current) fire(own.current, () => onClick(e));
    else onClick(e);
  };
  if (variant === "link") {
    return <button ref={setRef} type={type} className="k-link k-link--press" onClick={onClick} {...passProps(rest)} data-k-inner="control">{children}</button>;
  }
  // a framed button and a flat one are never the same element: the frame drawn into one would stay in the other
  return (
    <button key={cls[0]} ref={setRef} type={type} className={cls.join(" ")} data-k-answer-action={answer ? "" : undefined}
      data-primary={answer ? String(variant === "main") : undefined} aria-pressed={rest.role === "tab" || pressed == null ? undefined : String(!!pressed)}
      aria-selected={rest.role === "tab" && pressed != null ? !!pressed : undefined} onClick={handle} {...passProps(rest)} data-k-inner="control">
      <span className="k-in" data-k-inner="control">{children}{icon ? <Icon name={icon} /> : null}</span>
    </button>
  );
});

/** A compact choice from a short list (a role, a kind). label is required; options: [{ value, label }]. */
export const Select = forwardRef(function Select({ label, value, options = [], onChange, ...rest }, ref) {
  if (!label) throw new Error("Kalmex Select needs a label");
  return (
    <label className="k k-field k-select" data-k-inner="control">
      <span className="k-in" data-k-inner="control">
        <select ref={ref} aria-label={label} value={value} onChange={onChange} {...passProps(rest)} data-k-inner="control">
          {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
        <span className="k-select__turn" aria-hidden="true"><Icon name="down" /></span>
      </span>
    </label>
  );
});

/** A small round icon button. label is required: it is what screen readers say. A click shows a brief press
 *  and runs the action at once; it never hides (vanish is accepted and ignored). flat: as in Button. */
export const IconButton = forwardRef(function IconButton({ label, icon, onClick, vanish, flat, ...rest }, ref) {
  const plain = useContext(ExchangeArea) === "tools";
  if (!label) throw new Error("Kalmex IconButton needs a label");
  const own = useRef(null);
  const setRef = (n) => { own.current = n; if (typeof ref === "function") ref(n); else if (ref) ref.current = n; };
  const handle = (e) => { if (!onClick) return; if (own.current) fire(own.current, () => onClick(e)); else onClick(e); };
  return (
    <button ref={setRef} type="button" className={plain ? "k-flat k-ibtn" : flat ? "k-flat k-flat--line k-ibtn" : "k k-ibtn"} aria-label={label} onClick={handle} {...passProps(rest)} data-k-inner="control">
      <span className="k-in" data-k-inner="control"><Icon name={icon} /></span>
    </button>
  );
});

/** A state chip: neutral tag with a small colored dot. state: info | needs | done | failed | paused. */
export function Chip({ state = "info", children }) {
  const s = CHIP_STATES.includes(state) ? state : "info";
  return <span className={"k-chip" + (s === "info" ? "" : ` k-chip--${s}`)} data-k-inner="mark">{children}</span>;
}

/** A small glowing dot: a state mark (a window's title, a reply's model and cost, a running line). tone: "cyan" for
 *  information (the HUD's cyan), else the tone of where it sits; pulse: it breathes while something runs; dim: at rest;
 *  lead: it leads a line of words (inline, a gap after it, so it wraps with the first word).
 *  The kit declares it a mark (`data-k-inner`), so a test that finds boxes by their computed look knows it is no frame. */
export function Dot({ tone, pulse, dim, lead, ...rest }) {
  const cls = ["k-dot"];
  if (tone === "cyan") cls.push("k-dot--cyan");
  if (pulse) cls.push("k-dot--pulse");
  if (dim) cls.push("k-dot--dim");
  if (lead) cls.push("k-dot--lead");
  return <i className={cls.join(" ")} aria-hidden="true" {...passProps(rest)} data-k-inner="mark" />;
}

/** The room something will take while it is on its way: a quiet field, no words in it. width and height: the shape of a
 *  picture that comes; without them it is one line of text high. label: what a screen reader hears, once per place that waits. */
export function Skeleton({ width, height, label, ...rest }) {
  return <span className={"k-skeleton" + (width && height ? "" : " k-skeleton--line")} data-k-inner="mark" {...(label ? { role: "status" } : { "aria-hidden": "true" })}
    style={width && height ? { aspectRatio: `${width} / ${height}` } : undefined} {...passProps(rest)}>{label ? <span className="k-sr-only">{label}</span> : null}</span>;
}

/** One picture inside an answer: as wide as the words at most, never taller than the screen can show, its corners those of the
 *  text box. The Skeleton of the same size stands there until the picture is, so nothing moves when it comes. alt: what it
 *  shows; open: the name of the press that opens it large; waiting: what a screen reader hears meanwhile. */
export function Picture({ src, alt, width, height, open, waiting, onOpen, ...rest }) {
  const [there, setThere] = useState(false);
  const shape = { "--k-picture-ratio": width / height };
  return (
    <span className="k-picture" style={shape} data-there={there && src ? "" : undefined} data-k-inner="image" {...passProps(rest)}>
      {there && src ? null : <Skeleton width={width} height={height} label={waiting} />}
      {src ? <button type="button" aria-label={open} title={open} onClick={onOpen}>
        <img src={src} alt={alt} width={width} height={height} decoding="async" onLoad={() => setThere(true)} />
      </button> : null}
    </span>
  );
}

/**
 * A text field in a glass frame. label is required (screen readers).
 * type="password" (a password, a key, any secret) always has one eye inside the field that shows or hides what is
 * typed; revealLabel names it for screen readers. multiline (rows): a text area for longer words (notes).
 */
// What is typed stands at its own side: Hebrew at the right, English at the left (owner, 27 Dec: a Hebrew draft stood at the left)
export const Field = forwardRef(function Field({ label, type = "text", placeholder, value, defaultValue, onChange, revealLabel, glass, multiline, rows = 3, ...rest }, ref) {
  if (!label) throw new Error("Kalmex Field needs a label");
  const t = useKalmexT();
  const [shown, setShown] = useState(false);
  const secret = type === "password" && !multiline;
  const kind = secret && shown ? "text" : type;
  return (
    <label className={"k k-field" + glassClass(glass)} data-k-inner="control">
      <span className="k-in" data-k-inner="control">
        {multiline
          ? <textarea ref={ref} dir="auto" rows={rows} aria-label={label} placeholder={placeholder} value={value} defaultValue={defaultValue} onChange={onChange} {...passProps(rest)} data-k-inner="control" />
          : <input ref={ref} type={kind} dir={!secret && ["text", "search"].includes(type) ? "auto" : undefined} aria-label={label} placeholder={placeholder} value={value} defaultValue={defaultValue} onChange={onChange} {...passProps(rest)} data-k-inner="control" />}
        {secret ? (
          <button type="button" className="k-field__reveal" data-k-inner="control" aria-label={revealLabel || t("field.reveal")} aria-pressed={String(shown)}
            onClick={(e) => { e.preventDefault(); setShown((v) => !v); }}>
            <Icon name={shown ? "eye-off" : "eye"} />
          </button>
        ) : null}
      </span>
    </label>
  );
});

/* ---------- type ---------- */
export function Label({ tone, as: Tag = "span", children, ...rest }) {
  const cls = "k-label" + (tone === "gold" ? " k-label--gold" : tone === "ok" ? " k-label--ok" : tone === "bad" ? " k-label--bad" : "");
  return <Tag className={cls} {...passProps(rest)}>{children}</Tag>;
}
export function Title({ as: Tag = "h2", visuallyHidden = false, children, ...rest }) { return <Tag className={visuallyHidden ? "k-sr-only" : "k-title"} {...passProps(rest)}>{children}</Tag>; }
export function Display({ as: Tag = "p", children }) { return <Tag className="k-display">{children}</Tag>; }
/** A big number with an optional small unit ("48,200 cash"). */
export function Num({ value, unit }) { return <div className="k-num">{value}{unit ? <small>{unit}</small> : null}</div>; }
export function Row({ children }) { return <div className="k-row">{children}</div>; }
/** Secondary info in a row (a time, an amount). start: sits at the start instead of the end. */
export function Meta({ start, children }) { return <span className={"k-meta" + (start ? " k-meta--start" : "")}>{children}</span>; }
export function Up({ children }) { return <span className="k-up">{children}</span>; }
export function Push({ children }) { return <span className="k-push">{children}</span>; }
export function Hint({ children, ...rest }) { return <span className="k-hint" {...passProps(rest)}>{children}</span>; }
export function Note({ children }) { return <p className="k-note">{children}</p>; }
export function Text({ children }) { return <p className="k-text">{children}</p>; }
export function Lead({ children }) { return <p className="k-lead">{children}</p>; }

/* ---------- layout ---------- */
const HeadingLevel = createContext(2);
export function Page({ screen, hidden, children, ...rest }) {
  return <main className={"k-page" + (screen ? " k-page--screen" : "")} hidden={hidden} {...passProps(rest)}><HeadingLevel.Provider value={1}>{children}</HeadingLevel.Provider></main>;
}
/** A page section with its small label and title. */
export function Section({ label, title, titleId, children }) {
  const level = useContext(HeadingLevel);
  const Heading = `h${level}`;
  const id = titleId || (title ? "k-sec-" + idPart(title) : undefined);
  return (
    <section className="k-section" aria-labelledby={id}>
      {(label || title) && (
        <div className="k-section__head">{label ? <span className="k-label">{label}</span> : null}{title ? <Heading className="k-title" id={id}>{title}</Heading> : null}</div>
      )}
      <HeadingLevel.Provider value={Math.min(6, level + 1)}>{children}</HeadingLevel.Provider>
    </section>
  );
}
/** Items stacked one under the other, --k-gap-row apart, so two frames never touch; as="ul" for a list
 *  (no bullets: each item is its own part, a panel or a row). */
export function Stack({ as: Tag = "div", children, ...rest }) { return <Tag className="k-stack" {...passProps(rest)}>{children}</Tag>; }
export function Cluster({ children, glass, ...rest }) { return <div className={"k-cluster" + glassClass(glass)} {...passProps(rest)}>{children}</div>; }
/** A row of actions (Save, for one) that stays at the bottom of a scrolling window while its body scrolls. */
export function Actions({ children, ...rest }) { return <div className="k-actions" {...passProps(rest)}>{children}</div>; }
export function Bar({ children }) { return <div className="k-bar">{children}</div>; }
export function Grid({ cols = 2, children }) { return <div className={cols === 4 ? "k-grid-4" : "k-grid-2"}>{children}</div>; }
/** A list with a diamond before each line. Everything inside one line (a bold label, then its text) is one run of
 *  text in .k-list__line beside the diamond: it wraps like a sentence, so a label never becomes a column of its
 *  own that the line squeezes and breaks inside a word. */
export function List({ no, ordered, start, children }) {
  const Tag = ordered ? "ol" : "ul";
  return <Tag start={ordered ? start : undefined} className={"k-list" + (no ? " k-list--no" : "")}>{React.Children.map(children, (item) =>
    React.isValidElement(item) && item.type === "li"
      ? React.cloneElement(item, { "data-k-inner": "item" }, <span className="k-list__line">{item.props.children}</span>)
      : item)}</Tag>;
}
export function Dock({ children }) { return <div className="k-dock">{children}</div>; }
export function Foot({ children }) { return <footer className="k-foot">{children}</footer>; }

/* ---------- glass ---------- */
/** A panel: a glass window without a title bar. */
export function Panel({ tone, glass, children, ...rest }) {
  return <div className={"k k-panel" + (tone === "gold" ? " k-tone-gold" : "") + glassClass(glass)} {...passProps(rest)}><div className="k-in">{children}</div></div>;
}

export const DeckContext = createContext(null);

/** A window's title that is the name of the one thing in it: a press renames it in place. Enter or leaving the box keeps
 *  the new name, Escape and an empty box keep the old one. rename: { label, onRename, maxLength }. */
function Name({ title, titleData, titleId, rename }) {
  const [draft, setDraft] = useState(null);
  const press = useRef(null);
  const typed = useRef(null);
  const again = useRef(false);          // back to the name only when the keyboard ended it
  const open = draft !== null;
  const end = (keep, key) => {
    if (typed.current === null) return;
    const name = typed.current.trim();
    typed.current = null; again.current = key;
    setDraft(null);
    if (keep && name && name !== title) rename.onRename(name);
  };
  useEscapeFirst(open, () => end(false, true));
  useEffect(() => { if (!open && again.current) { again.current = false; press.current?.focus(); } }, [open]);
  const type = (value) => { typed.current = value; setDraft(value); };
  if (open) {
    return <><span className="k-sr-only" id={titleId} role="heading" aria-level={2}>{title}</span>
      <input className="k-win__name" data-k-inner="control" aria-label={rename.label} value={draft} maxLength={rename.maxLength} autoFocus dir="auto"
        onFocus={(e) => e.target.select()} onChange={(e) => type(e.target.value)} onBlur={() => end(true, false)}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); end(true, true); } }} /></>;
  }
  return <span className="k-label" id={titleId} role="heading" aria-level={2}>
    <button ref={press} type="button" className="k-win__rename" data-k-inner="control" title={rename.label} onClick={() => type(title)}><Data of={titleData}>{title}</Data></button></span>;
}

/**
 * A glass window with a title bar (dot, title, More, Open) and a body that scrolls inside.
 * Inside a <Deck> it can be dragged and resized, and Open or a click on it opens its center.
 */
/** short: a shorter title for a phone, where the full one would wrap (screen readers keep the full one). */
// titleData: the title is someone's data ("person" | "model" | "business", a business's own name), drawn through Data
// overlay: the window is the frame of an overlay (a Dialog draws it): its own frame (the window, its bar) says so by
// `data-k-overlay`, so the chat's browser test checks only what is drawn in its body
export function Window({ id, title, titleData, rename, short, center, tone, more, corners = true, movable, onOpen, onBack, onClose, overlay, tools, children, ...rest }) {
  const t = useKalmexT();
  const deck = useContext(DeckContext);
  const self = useRef(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const escape = (e) => {
      if (e.key !== "Escape" || e.defaultPrevented || document.querySelector("[data-k-pop], .k-dialog")) return;
      const wins = [...document.querySelectorAll('.k-win')].filter((w) => w.querySelector(':scope > .k-in > .k-win__bar > [data-k-close]'));
      if (wins.at(-1) !== self.current || !close.current) return;
      e.preventDefault(); close.current();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, []);
  const [showMore, setShowMore] = useState(false);
  const key = idPart(id);
  const titleId = `k-win-${key}-title`, moreId = `k-win-${key}-more`;
  const isMovable = movable ?? !!deck;
  const open = () => {
    const go = onOpen || (deck && deck.onOpen ? () => deck.onOpen(id, self.current) : null);
    if (go && self.current) fire(self.current, go);
  };
  const onBodyClick = (e) => {
    if (e.target.closest("a, button, input, select, textarea, label, [data-k-no-open]")) return;
    open();
  };
  const onBodyKey = (e) => {
    if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); open(); }
  };
  const cls = ["k", "k-win"];
  if (tone === "gold") cls.push("k-tone-gold");
  if (!corners) cls.push("k-win--plain");
  const head = [<Dot key="d" />, rename ? <Name key="l" {...{ title, titleData, titleId, rename }} /> : <Data key="l" of={titleData} part="k-label" id={titleId} role={isMovable ? undefined : "heading"} aria-level={isMovable ? undefined : 2}>{short ? <><span className="k-win__long">{title}</span><span className="k-win__short" aria-hidden="true">{short}</span></> : title}</Data>];
  // only a window that opens a center is clickable (its body shows a pointer); every other body is plain
  const opens = !!(onOpen || center || (deck && deck.onOpen));
  return (
    <section ref={self} className={cls.join(" ")} data-k-id={id} data-k-opens={opens ? "true" : undefined} aria-labelledby={titleId} {...passProps(rest)}
      data-k-overlay={overlay || undefined}>
      <div className="k-in" data-k-overlay={overlay || undefined}>
        <div className="k-win__bar" data-k-overlay={overlay || undefined}>
          {onBack ? (
            <button type="button" className="k k-ibtn" data-k-inner="control" data-k-back="" aria-label={t("window.back")} onClick={onBack}>
              <span className="k-in" data-k-inner="control"><Icon name="back" /></span>
            </button>
          ) : null}
          {isMovable
            ? <button type="button" className="k-win__handle" aria-pressed="false" data-k-inner="control">{head}</button>
            : <div className="k-win__handle" data-k-overlay={overlay || undefined}>{head}</div>}
          {tools ? <div className="k-win__tools">{tools}</div> : null}
          {more ? (
            <button type="button" className="k k-ibtn" data-k-inner="control" data-k-more="" aria-expanded={String(showMore)} aria-controls={moreId}
              aria-label={t("window.more", { title })} onClick={() => setShowMore((v) => !v)}>
              <span className="k-in" data-k-inner="control"><Icon name="more" /></span>
            </button>
          ) : null}
          {center ? (
            <button type="button" className="k k-ibtn" data-k-inner="control" data-k-open="" aria-label={t("window.open", { center })} onClick={open}>
              <span className="k-in" data-k-inner="control"><Icon name="open" /></span>
            </button>
          ) : null}
          {onClose ? (
            <button type="button" className="k k-ibtn" data-k-inner="control" data-k-close="" aria-label={t("window.close")} onClick={onClose}>
              <span className="k-in" data-k-inner="control"><Icon name="close" /></span>
            </button>
          ) : null}
        </div>
        <div className="k-win__body" tabIndex={0} onClick={onBodyClick} onKeyDown={onBodyKey}>
          {children}
          {more ? <p className="k-win__more" id={moreId} hidden={!showMore}>{more}</p> : null}
        </div>
      </div>
      {isMovable ? <div className="k-win__grip" aria-hidden="true" /> : null}
    </section>
  );
}

/**
 * A compact menu: one row per place, a small icon and the name, an optional note at the end.
 * label is what screen readers call the list. Rows are MenuItem (a real button) or MenuFold.
 */
export function Menu({ label, children, keyboard = true, onKeyDown, ...rest }) {
  const keys = (e) => {
    onKeyDown?.(e);
    if (!keyboard || e.defaultPrevented || !["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
    const rows = tabStops(e.currentTarget, ":scope > li > button.k-menu__item");
    const current = rows.indexOf(document.activeElement);
    if (current < 0) return;
    const next = e.key === "Home" ? rows[0] : e.key === "End" ? rows.at(-1)
      : rows[(current + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length];
    e.preventDefault();
    next.focus();
  };
  return <ul className="k-menu" role="list" aria-label={label} onKeyDown={keys} {...passProps(rest)}>{children}</ul>;
}

/**
 * One menu row. icon: a kit icon name or a mark (ProviderMark); note: a short word at the end (a role, a state);
 * go: that word is what pressing the row does (Connect), so it is drawn as an action; pressed: the
 * row that is open now; tone "bad" for a destructive row. Without onClick the row only shows.
 */
export const MenuItem = forwardRef(function MenuItem({ icon, note, go = false, pressed, tone, onClick, bare = false, children, ...rest }, ref) {
  const own = useRef(null);
  const setRef = (n) => { own.current = n; if (typeof ref === "function") ref(n); else if (ref) ref.current = n; };
  const cls = ["k-menu__item"];
  if (tone === "bad") cls.push("k-menu__item--bad");
  const body = (
    <span className="k-in" data-k-inner="control">
      <span className="k-menu__icon" aria-hidden="true">{typeof icon === "string" ? <Icon name={icon} /> : icon || null}</span>
      <span className="k-menu__name">{children}</span>
      {note ? <span className={go ? "k-menu__note k-menu__note--go" : "k-menu__note"}>{note}</span> : null}
    </span>
  );
  // a row that opens something is an interactive kit part: ears on hover, the light sweep on press
  const handle = (e) => { if (own.current) fire(own.current, () => onClick(e)); else onClick(e); };
  const row = onClick
    ? <button ref={setRef} type="button" className={"k " + cls.join(" ")} aria-current={pressed ? "true" : undefined} onClick={handle} {...passProps(rest)} data-k-inner="control">{body}</button>
    : <div className={cls.join(" ")} aria-current={pressed ? "true" : undefined} {...passProps(rest)}>{body}</div>;
  // bare: the row alone, for a menu that puts something beside it in the same list item
  return bare ? row : <li>{row}</li>;
});

/**
 * A menu row that opens to show more underneath (a form, a group of settings). open/onToggle make it
 * controlled; without them it keeps its own state (defaultOpen). note: a state shown at the end.
 * data-wrap-name: the title is a name of any length: two lines while closed, whole once open.
 * icon: a kit icon name or a mark (ProviderMark); label: the title in words, when the title is not a plain string;
 * action: one button beside the row, outside the part that opens it.
 */
export function MenuFold({ id, icon, title, label = title, action = null, note, tone, open, defaultOpen = false, onToggle, children, ...rest }) {
  const t = useKalmexT();
  const [own, setOwn] = useState(defaultOpen);
  const isOpen = open ?? own;
  const bodyId = `k-fold-${idPart(id || label)}`;
  const trigger = useRef(null);
  const body = useRef(null);
  const focusOnOpen = useRef(false);
  const setExpanded = (next) => { if (onToggle) onToggle(next); else setOwn(next); };
  const toggle = (e) => {
    focusOnOpen.current = !isOpen && isKeyboardActivation(e);
    setExpanded(!isOpen);
  };
  useLayoutEffect(() => {
    if (!isOpen || !focusOnOpen.current) return;
    focusOnOpen.current = false;
    tabStops(body.current)[0]?.focus();
  }, [isOpen]);
  const escape = (e) => {
    if (!isOpen || e.key !== "Escape" || e.defaultPrevented) return;
    e.preventDefault();
    e.stopPropagation();
    setExpanded(false);
    trigger.current?.focus({ preventScroll: true });
  };
  const cls = ["k-menu__item", "k-menu__fold"];
  if (tone === "bad") cls.push("k-menu__item--bad");
  return (
    <li className={action ? "k-menu__group k-menu__pair" : "k-menu__group"} data-open={isOpen ? "true" : "false"} {...passProps(rest)}>
      <button ref={trigger} type="button" className={"k " + cls.join(" ")} data-k-inner="control" aria-expanded={String(isOpen)} aria-controls={bodyId}
        aria-label={isOpen ? t("menu.close", { title: label }) : t("menu.open", { title: label })} onClick={toggle} onKeyDown={escape}>
        <span className="k-in" data-k-inner="control">
          <span className="k-menu__icon" aria-hidden="true">{typeof icon === "string" ? <Icon name={icon} /> : icon || null}</span>
          <span className="k-menu__name">{title}</span>
          {note ? <span className="k-menu__note">{note}</span> : null}
          <span className="k-menu__turn" aria-hidden="true"><Icon name="down" /></span>
        </span>
      </button>
      {action}
      <div ref={body} className="k-menu__body" id={bodyId} hidden={!isOpen} onKeyDown={escape}>{children}</div>
    </li>
  );
}

/**
 * A table with fixed columns that line up across every row: cols is the grid template ("2fr 1fr auto");
 * head: the column names; stack: on a phone each row stacks its cells. Rows are TableRow.
 */
/** end: the last column sits at the end edge (actions and states line up on the right in English).
 *  figures: a table of figures (an answer's table, a form of fields in an answer): no value is ever cut. Its cells wrap
 *  between words and never clip; its columns are never narrower than their longest word (by default one per head,
 *  `minmax(min-content, 1fr)`; a caller's own `cols` gives each a `min-content` minimum), so a figure never breaks
 *  inside, and a table wider than its room scrolls sideways inside its own focusable region (S28 - CHAT-PANEL-NARROW
 *  fix 1). */
export function Table({ cols, head = [], label, stack = true, end = false, figures = false, children, ...rest }) {
  // a table of figures: by default one column per head, each at least its longest word
  const template = cols || (figures ? `repeat(${Math.max(1, head.length)}, minmax(min-content, 1fr))` : "1fr");
  const table = (
    <div className={"k-table" + (stack ? " k-table--stack" : "") + (end ? " k-table--end" : "") + (figures ? " k-table--figures" : "")}
      role="table" aria-label={label} style={{ "--k-table-cols": template }} {...passProps(rest)}>
      {head.length ? <div className="k-table__head" role="row">{head.map((h, i) => <span key={i} role={h ? "columnheader" : "cell"}>{h}</span>)}</div> : null}
      {children}
    </div>
  );
  return figures ? <SideScroll label={label} snap>{table}</SideScroll> : table;
}

/** A part that scrolls sideways: while more of it lies beyond an edge, that edge carries
 *  the kit's mark (`data-k-more`: "start", "end" or "both"; kit.css fades that edge, mirrored in right to left), so a
 *  word or figure cut at the edge reads as going on, never as a whole, shorter one. A table of figures sits in one
 *  (`Table figures`, which also snaps to a column's start); so do the chat's attached files. `label` makes it a named,
 *  focusable region (a table); without it the parts inside take the focus. snap: at rest it stops at a child's start
 *  (a table's column), so nothing is split at the start edge. */
export function SideScroll({ label, snap, children, ...rest }) {
  const self = useRef(null);
  useLayoutEffect(() => {
    const el = self.current;
    if (!el) return undefined;
    const mark = () => {
      const room = el.scrollWidth - el.clientWidth;
      const gone = Math.abs(el.scrollLeft);               // from the start edge (negative in right to left)
      const start = room > 0 && gone > 0.5;
      const end = room > 0 && room - gone > 0.5;
      const more = start && end ? "both" : start ? "start" : end ? "end" : null;
      if (more) { if (el.getAttribute("data-k-more") !== more) el.setAttribute("data-k-more", more); }
      else if (el.hasAttribute("data-k-more")) el.removeAttribute("data-k-more");
    };
    mark();
    el.addEventListener("scroll", mark, { passive: true });
    const watch = typeof ResizeObserver === "function" ? new ResizeObserver(mark) : null;
    if (watch) { watch.observe(el); for (const child of el.children) watch.observe(child); }
    return () => { el.removeEventListener("scroll", mark); if (watch) watch.disconnect(); };
  }, [children]);
  const named = label ? { role: "region", tabIndex: 0, "aria-label": label } : {};
  return <div ref={self} className={snap ? "k-sidescroll k-sidescroll--snap" : "k-sidescroll"} {...named} {...passProps(rest)}>{children}</div>;
}

/** One table row: its cells in column order. dim: shown but not usable now; onClick: the whole row opens something. */
// A row's own click: one that started on the row, not in a control inside it (a button, a link, a field) and not in a
// dialog a part of the row opened (a portal: outside the row on the page, inside it for React's events).
const CONTROL = 'button,a[href],input,select,textarea,[role="dialog"],[role="menu"]';
function rowOwn(e) {
  const row = e && e.currentTarget, at = e && e.target;
  if (!row || !at || typeof row.contains !== "function" || typeof at.closest !== "function") return true;
  if (!row.contains(at)) return false;
  const control = at.closest(CONTROL);
  return !control || control === row || !row.contains(control);
}

export const TableRow = forwardRef(function TableRow({ dim, onClick, children, ...rest }, ref) {
  const cls = ["k-table__row"];
  if (dim) cls.push("k-table__row--dim");
  const cells = React.Children.map(children, (c, i) => <span key={i} role="cell" className={c && c.props && c.props["data-wrap"] ? "k-table__wrap" : undefined}>{c}</span>);
  if (!onClick) return <div ref={ref} className={cls.join(" ")} role="row" {...passProps(rest)}>{cells}</div>;
  return (
    <div ref={ref} className={cls.join(" ")} role="row" tabIndex={0} onClick={(e) => { if (rowOwn(e)) onClick(e); }}
      onKeyDown={(e) => { if ((e.key === "Enter" || e.key === " ") && rowOwn(e)) { e.preventDefault(); onClick(e); } }} {...passProps(rest)}>{cells}</div>
  );
});

/** A section head: the title, its state once (a Chip), a short note, and one action at the end. */
export function SectionHead({ title, state = null, note, action = null, as: Tag = "h3", ...rest }) {
  return (
    <div className="k-sechead" {...passProps(rest)}>
      <Tag className="k-sechead__title">{title}</Tag>
      {state}
      {action ? <span className="k-sechead__end">{action}</span> : null}
      {note ? <span className="k-sechead__note">{note}</span> : null}
    </div>
  );
}

/**
 * A form row: a fixed label column, then one control column holding the control (a Field, a Choice, a Select
 * or plain Text) and, after it, an optional action; note: a short line under the control (noteId: its id, so the
 * control can name it in aria-describedby). split: two fields side by side inside the control column, the
 * first twice as wide (split="end": the second), under each other on a phone (a city and its postal code). The label is plain text: it names the control for screen readers
 * through the control's own label.
 */
export function FormRow({ label, action = null, note, noteId, split = false, children, ...rest }) {
  return (
    <div className={split ? `k-formrow k-formrow--split${split === "end" ? " k-formrow--split-end" : ""}` : "k-formrow"} {...passProps(rest)}>
      <span className="k-formrow__label">{label}</span>
      <div className="k-formrow__ctl">{children}{action}</div>
      {note ? <span className="k-formrow__note" id={noteId}>{note}</span> : null}
    </div>
  );
}

/* ---------- popover, choice, dialog ---------- */

/** Where a popover goes: right under its anchor (a small gap) when it fits there or there is more room below,
 *  else right above it; it never covers its anchor and never runs past the screen: maxHeight is the room on its
 *  side, and a taller list scrolls inside. Its start edge on the anchor's start edge (grow: "end") or its end edge
 *  on the anchor's end edge (grow: "start"). h: the popover's natural height (its own offsetHeight by default). */
export function placePopover(anchor, pop, { grow = "end", side = "block", margin = 12, gap = 6, rtl = false, h = pop.offsetHeight } = {}) {
  const a = anchor.getBoundingClientRect();
  const w = pop.offsetWidth;
  const vw = window.innerWidth, vh = window.innerHeight;
  // A compact HUD has a height limit below the orb. The phone has its own
  // header. Leave some of the transcript visible even for a very long menu.
  const aboveComposer = (composer, bottom) => {
    const panel = composer.closest('[data-hud="chat-panel"]');
    const bounds = panel.getBoundingClientRect();
    const limit = parseFloat(getComputedStyle(panel).maxHeight);
    const top = panel.dataset.phone ? bounds.top : Math.max(margin, bounds.bottom - (limit || vh));
    const available = Math.max(0, bottom - top - margin);
    const maxHeight = available - (panel.querySelector('[data-hud="transcript"]') ? Math.min(120, available / 3) : 0);
    const height = Math.min(h, maxHeight);
    return { top: bottom - height, maxHeight, reserve: composer.getBoundingClientRect().top - bottom + height + margin };
  };
  // Keep controls attached to the chat out of the writing and reading areas.
  // In a narrow layout the transcript yields a strip above the composer.
  const chat = anchor.closest?.('[data-hud="composer"], [data-hud="corner-bottom"]');
  if (chat) {
    const composer = document.querySelector('[data-hud="composer"]');
    const box = composer?.getBoundingClientRect();
    const floor = Math.min(vh - margin, a.top - margin);
    if (box) {
      const left = rtl ? box.left - margin - w : box.right + margin;
      if (left >= margin && left + w <= vw - margin) {
        const bottom = Math.min(floor, ...Array.from(document.querySelectorAll('[data-hud="corner-bottom"]'),
          node => node.getBoundingClientRect().top - margin));
        const maxHeight = Math.max(0, bottom - margin);
        const edge = rtl ? a.left : a.right - w;
        const aligned = anchor.closest('[data-hud="corner-bottom"]') ? (rtl ? Math.min(edge, left) : Math.max(edge, left)) : left;
        return { top: bottom - Math.min(h, maxHeight), left: aligned, maxHeight, side: "beside" };
      }
      const bottom = Math.min(floor, box.top - margin);
      const edge = rtl ? box.left : box.right - w;
      return { ...aboveComposer(composer, bottom), left: Math.max(margin, Math.min(edge, vw - margin - w)), side: "above" };
    }
  }
  // What explains or shares an answer opens beside the chat: after it, where it covers neither the answer nor the cards
  // that wait before it; before it on a screen where the chat reaches the end (no cards stand there).
  if (side === "chat") {
    const column = anchor.closest('[data-hud="chat-panel"]')?.getBoundingClientRect() || a;
    const before = rtl ? vw - column.right : column.left;
    const after = rtl ? column.left : vw - column.right;
    const last = after >= 180;
    const room = last ? after : before;
    const sheet = vw < 600 || room < 180;
    const width = sheet ? vw - 2 * margin : Math.min(320, room - 2 * margin);
    // a sheet ends above the chat's typing box, never over it (it stays in reach while the sheet is open)
    const composer = sheet && anchor.closest('[data-hud="chat-panel"]')?.querySelector('[data-hud="composer"]');
    if (composer) return { ...aboveComposer(composer, composer.getBoundingClientRect().top - margin), left: margin, width, side: "sheet" };
    const corner = last && !sheet ? Array.from(document.querySelectorAll('[data-hud="corner-bottom"]'), node => node.getBoundingClientRect().top - margin) : [];
    const floor = Math.min(vh - margin, ...corner);
    const maxHeight = floor - margin;
    const right = last !== rtl;
    return { left: sheet ? margin : right ? column.right + gap : column.left - gap - width,
      top: sheet ? Math.max(margin, floor - Math.min(h, maxHeight)) : Math.max(margin, Math.min(a.top, floor - h)),
      width, maxHeight, side: sheet ? "sheet" : right ? "right" : "left" };
  }
  // side "start": on the anchor's own row, before it (left of it, right of it in right to left), centred on it;
  // when that does not fit on the screen it opens under the anchor as usual
  if (side === "start") {
    const left = rtl ? a.right + gap : a.left - gap - w;
    if (left >= margin && left + w <= vw - margin) {
      const top = Math.max(margin, Math.min(a.top + (a.height - h) / 2, vh - margin - h));
      return { top, left, maxHeight: Math.max(80, vh - 2 * margin), side: "start" };
    }
  }
  const below = Math.max(0, vh - margin - (a.bottom + gap));
  const above = Math.max(0, a.top - gap - margin);
  const under = below >= h || below >= above;
  const room = under ? below : above;
  const top = under ? a.bottom + gap : a.top - gap - Math.min(h, room);
  // grow "end": the box starts at the anchor's start edge; grow "start": it ends at the anchor's end edge
  const startEdge = rtl ? a.right - w : a.left;
  const endEdge = rtl ? a.left : a.right - w;
  let left = grow === "start" ? endEdge : startEdge;
  left = Math.max(margin, Math.min(left, vw - margin - w));
  return { top, left, maxHeight: room, side: under ? "below" : "above" };
}

/**
 * A popover: a glass panel placed by the kit next to the control that opened it: under it or above it, never over
 * it, always inside the screen (a list taller than the room scrolls inside). The anchor carries
 * data-k-pop-anchor (the popover's data-k-pop id) while it is open, for the design checks. anchor: the element it belongs to;
 * onClose: Escape, a click outside or the anchor; grow: "end" (default) or "start"; label: for screen readers.
 */
export function Popover({ anchor, onClose, grow = "end", side = "block", label, role = "dialog", minWidth, onWheel, onTouchStart, onTouchMove, initialFocus, children, ...rest }) {
  const self = useRef(null);
  const close = useRef(onClose);
  close.current = onClose;
  const [pos, setPos] = useState(null);
  useOverlayFocus(self, pos !== null && role === "dialog", { anchor, initialFocus, close });
  const id = useRef(`pop-${Math.random().toString(36).slice(2, 10)}`);
  useLayoutEffect(() => {
    const el = self.current;
    if (!el || !anchor) return undefined;
    anchor.setAttribute("data-k-pop-anchor", id.current);
    const rtl = getComputedStyle(el).direction === "rtl";
    const control = anchor.closest('[data-hud="composer"], [data-hud="corner-bottom"]');
    const composer = control || side === "chat" ? document.querySelector('[data-hud="composer"]') : null;
    const log = composer?.closest('[data-hud="chat-panel"]')?.querySelector('[data-hud="transcript"]');
    const reserve = height => {
      if (!log || log.style.marginBlockEnd === height) return;
      const end = log.scrollHeight - log.scrollTop - log.clientHeight < 4;
      log.style.marginBlockEnd = height;
      if (end) log.scrollTop = log.scrollHeight;
    };
    const place = event => {
      // Measuring without a limit would scroll the menu back to its first row.
      if (event?.target?.nodeType && el.contains(event.target)) return;
      // the natural height, measured without the last room limit; without a limit nothing scrolls, so the row the person
      // scrolled to is taken again after it
      const limit = el.style.maxHeight, inner = el.querySelector(":scope > .k-in"), at = inner.scrollTop;
      el.style.maxHeight = "none";
      const h = el.offsetHeight;
      el.style.maxHeight = limit;
      if (at) inner.scrollTop = at;
      const next = placePopover(anchor, el, { grow, side, rtl, h });
      reserve(next.reserve ? next.reserve + "px" : "");
      setPos((p) => (p && p.top === next.top && p.left === next.left && p.width === next.width && p.maxHeight === next.maxHeight ? p : next));
    };
    place();
    // a click in another popover (a Choice's list opened inside this one) is not outside
    const outside = (e) => {
      const t = e.target;
      if (!el.contains(t) && !anchor.contains(t) && !(t.closest && t.closest("[data-k-pop]"))) close.current && close.current();
    };
    // Escape closes the innermost popover only (a Choice's list inside this one closes first)
    const escape = (e) => {
      if (e.key !== "Escape") return;
      const pops = document.querySelectorAll("[data-k-pop]");
      if (pops.length && pops[pops.length - 1] !== el) return;
      if (el.contains(e.target) && e.target.closest?.(foldEscapeTarget)) return;
      e.preventDefault(); e.stopPropagation(); close.current?.();
      if (role !== "dialog" && role !== "note") anchor.focus?.();
    };
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("keydown", escape, true);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    const ro = typeof ResizeObserver === "function" ? new ResizeObserver(place) : null;
    if (ro) ro.observe(el);
    if (composer) ro?.observe(composer);
    return () => {
      reserve("");
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("keydown", escape, true);
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
      if (ro) ro.disconnect();
      anchor.removeAttribute("data-k-pop-anchor");
    };
  }, [anchor, grow, side]);
  const style = pos ? { top: pos.top, left: pos.left, width: pos.width, maxHeight: pos.maxHeight, ...(minWidth ? { minWidth } : {}) }
    : { visibility: "hidden", top: 0, left: 0, ...(minWidth ? { minWidth } : {}) };
  return createPortal(
    <div ref={self} className="k k-panel k-pop" data-k-overlay="popover" role={role === "note" ? "region" : role} data-k-note={role === "note" ? "" : undefined} aria-modal={role === "dialog" ? "true" : undefined} aria-label={label} tabIndex={role === "dialog" ? -1 : undefined} style={style} data-k-pop={id.current}
      data-side={pos ? pos.side : undefined} onWheel={onWheel}
      onTouchStart={onTouchStart} onTouchMove={onTouchMove} {...passProps(rest)}>
      <div className="k-in" data-k-overlay="popover">{children}</div>
    </div>, document.body);
}

/**
 * A choice: one dropdown control showing the current value with an arrow; a click opens a list in a popover,
 * searchable when it is long. label is required (screen readers). options: [{ value, label, note, words }];
 * value: the chosen option's value; onChange(value, option). searchLabel: the search field's label (shown when
 * the list is longer than `searchAfter`); empty: the words shown with no value. The list opens right under its
 * field (or above it when there is more room there), never over it; it shows about eight rows and scrolls inside
 * (the search at its top narrows it). more is no longer used: every match is in the list.
 * Every list opens with the chosen row in focus (or the first): the arrow keys, Home and End move through it,
 * Enter picks, Escape closes; the chosen row has the kit's current look, stronger than the hover.
 * roll: a list that goes round (times of day): about six rows (roll={n} for another number) around the chosen
 * value, the end joined to the start (23:30, 00:00, 00:30), rolled one row at a time by the wheel, a finger or
 * the arrow keys at its edge, a page at a time by the Earlier and Later rows; never a scrollbar, no search field.
 */
// An option written in its own language (a language's native name) carries lang, and dir, so a screen
// reader reads it with that language's rules, not the page's.
// an option in another language keeps its language; an option that is someone's data (data: "person" | "model" |
// "business", a country or a place the business chose) is drawn through Data
const tagged = (o) => (o && o.lang ? <span lang={o.lang} dir={o.dir || undefined}><Data of={o.data}>{o.label}</Data></span> : <Data of={o && o.data}>{o && o.label}</Data>);
// Search when the opening can type (keyboard, mouse, pen), else the current row (a touch opening).
function choiceInitialFocus(panel, { typing } = {}) {
  const row = panel.querySelector('[data-row][aria-current="true"]') || panel.querySelector("[data-row]");
  row?.scrollIntoView({ block: "nearest" });
  return (typing && panel.querySelector('input[type="search"]')) || row;
}

export const Choice = forwardRef(function Choice({ label, value, options = [], onChange, disabled, icon, empty = "", searchLabel, searchAfter = 8, noMatch = "", more, roll = false, "aria-disabled": ariaDisabled, "aria-describedby": describedBy, ...rest }, ref) {
  if (!label) throw new Error("Kalmex Choice needs a label");
  const t = useKalmexT();
  const locked = ariaDisabled === true || ariaDisabled === "true";
  const own = useRef(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [from, setFrom] = useState(0);
  const [focusRow, setFocusRow] = useState(null);
  const touch = useRef(null);
  const setRef = (n) => { own.current = n; if (typeof ref === "function") ref(n); else if (ref) ref.current = n; };
  const chosen = options.find((o) => o.value === value);
  const searching = !roll && options.length > searchAfter;
  const q = query.trim().toLowerCase();
  const matches = q ? options.filter((o) => `${o.label} ${o.note || ""} ${o.words || ""}`.toLowerCase().includes(q)) : options;
  const pick = (o) => { setOpen(false); setQuery(""); if (onChange && o.value !== value) onChange(o.value, o); };
  const listId = `k-choice-${idPart(label)}`;
  // Rolling lists keep their compact circular window; ordinary lists render every match.
  const n = matches.length;
  // a rolling list: about six rows (and its Earlier and Later rows), the end joined to the start
  const rows = roll ? Math.max(3, Math.min(typeof roll === "number" ? roll : 6, n)) : 8;
  const ring = (i) => ((i % (n || 1)) + (n || 1)) % (n || 1);
  const shown = roll ? Array.from({ length: Math.min(rows, n) }, (_, k) => matches[ring(from + k)]) : matches;
  const opening = () => {
    const i = options.findIndex((o) => o.value === value);
    setFrom(roll ? ring((i < 0 ? 0 : i) - Math.floor(rows / 2)) : 0);
    setFocusRow(i < 0 ? null : String(value));
  };
  const rollBy = (d) => setFrom((f) => ring(f + d));
  // A rolling list can replace the focused row during navigation. Opening focus belongs to Popover.
  useLayoutEffect(() => {
    if (!open || !roll) return;
    const list = document.getElementById(listId);
    if (!list?.closest("[data-k-pop][data-side]")) return;
    const rowsHere = [...list.querySelectorAll("[data-row]")];
    const target = rowsHere.find((row) => row.dataset.row === focusRow) || rowsHere[0];
    if (target && document.activeElement !== target) {
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "nearest" });
    }
  }, [open, roll, from, focusRow, listId]);
  const keys = (e) => {
    const list = document.getElementById(listId);
    if (!list) return;
    const items = [...list.querySelectorAll("[data-row]")];
    const i = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const d = e.key === "ArrowDown" ? 1 : -1;
      if (roll && i >= 0 && ((d > 0 && i === items.length - 1) || (d < 0 && i === 0))) {
        rollBy(d);                                             // the list rolls on; the focus stays at its edge
        setFocusRow(String(matches[ring(from + i + d)].value));
        return;
      }
      const next = items[i < 0 ? 0 : (i + d + items.length) % items.length];
      if (next) { setFocusRow(next.dataset.row); next.focus({ preventScroll: true }); next.scrollIntoView({ block: "nearest" }); }
    } else if ((e.key === "Home" || e.key === "End") && i >= 0) {
      e.preventDefault();
      const next = e.key === "Home" ? items[0] : items[items.length - 1];
      if (next) { setFocusRow(next.dataset.row); next.focus({ preventScroll: true }); next.scrollIntoView({ block: "nearest" }); }
    } else if (!roll && (e.key === "PageDown" || e.key === "PageUp")) {
      e.preventDefault();
      const scroller = list.closest(".k-pop__list");
      const step = items.length > 1 ? Math.abs(items[1].offsetTop - items[0].offsetTop) : items[0]?.offsetHeight;
      const page = Math.max(1, Math.floor(scroller.clientHeight / (step || 42)));
      const start = i < 0 ? Math.max(0, items.findIndex((item) => item.dataset.row === String(value))) : i;
      const next = items[Math.max(0, Math.min(items.length - 1, start + (e.key === "PageDown" ? page : -page)))];
      if (next) { setFocusRow(next.dataset.row); next.focus({ preventScroll: true }); next.scrollIntoView({ block: "nearest" }); }
    }
  };
  const rolling = {
    onKeyDown: keys,
    ...(roll ? {
      onWheel: (e) => rollBy(e.deltaY > 0 ? 1 : -1),
      onTouchStart: (e) => { touch.current = e.touches[0].clientY; },
      onTouchMove: (e) => {
        if (touch.current == null) return;
        const d = touch.current - e.touches[0].clientY;
        if (Math.abs(d) >= 30) { rollBy(Math.round(d / 30)); touch.current = e.touches[0].clientY; }
      },
    } : {}),
  };
  return (
    <div className="k-choice" data-open={open ? "true" : "false"} data-value={value == null ? "" : String(value)} {...passProps(rest)}>
      <button ref={setRef} type="button" className="k k-choice__btn" data-k-inner="control" aria-label={label} aria-haspopup={locked ? undefined : "dialog"}
        aria-expanded={locked ? undefined : String(open)} aria-controls={open ? listId : undefined} aria-disabled={locked ? "true" : undefined}
        aria-describedby={describedBy} disabled={disabled} onClick={() => { if (locked) return; if (!open) opening(); setOpen((v) => !v); setQuery(""); }}>
        <span className="k-in" data-k-inner="control">
          {icon ? <span className="k-choice__icon" aria-hidden="true"><Icon name={icon} /></span> : null}
          <span className="k-choice__value">{chosen ? tagged(chosen.short ? { ...chosen, label: chosen.short } : chosen) : empty}</span>
          <span className="k-choice__turn" aria-hidden="true"><Icon name="down" /></span>
        </span>
      </button>
      {open && !locked ? (
        <Popover anchor={own.current} onClose={() => { setOpen(false); setQuery(""); }} label={label} minWidth={Math.max(220, own.current ? own.current.offsetWidth : 0)} initialFocus={choiceInitialFocus} {...rolling}>
          {searching ? (
            // the search is part of the list's panel (a line at its top), never a second copy of the field
            <label className="k-pop__search" data-k-inner="control">
              <input type="search" data-k-inner="control" aria-label={searchLabel || label} name={`${listId}-search`} placeholder={searchLabel || ""} autoComplete="off"
                value={query} onChange={(e) => setQuery(e.target.value)} />
            </label>
          ) : null}
          {matches.length ? (
            <div className="k-pop__list" data-roll={roll ? "true" : undefined}>
            <Menu label={label} id={listId} keyboard={false}>
              {roll ? <MenuItem icon="up" onClick={() => rollBy(-(rows - 1))} data-roll="earlier">{t("choice.earlier")}</MenuItem> : null}
              {shown.map((o) => (o.extra ? (
                <li key={String(o.value)} className="k-menu__pair">
                  <MenuItem bare icon={o.icon} note={o.note} pressed={o.value === value} onClick={() => pick(o)} data-row={String(o.value)}>{tagged(o)}</MenuItem>
                  <IconButton icon={o.extra.icon} label={o.extra.label} vanish={false} onClick={() => { setOpen(false); setQuery(""); o.extra.onClick(o); }} data-row-extra={String(o.value)} />
                </li>
              ) : o.off ? (                                  // listed, cannot be chosen: its note says why
                <MenuItem key={String(o.value)} icon={o.icon} note={o.note} data-off={String(o.value)}>{tagged(o)}</MenuItem>
              ) : (
                <MenuItem key={String(o.value)} icon={o.icon} note={o.note} pressed={o.value === value} onClick={() => pick(o)} data-row={String(o.value)}>{tagged(o)}</MenuItem>
              )))}
              {roll ? <MenuItem icon="down" onClick={() => rollBy(rows - 1)} data-roll="later">{t("choice.later")}</MenuItem> : null}
            </Menu>
            </div>
          ) : <Hint>{noMatch}</Hint>}
        </Popover>
      ) : null}
    </div>
  );
});

/**
 * A dialog: a compact question or a wide reading window (reading). title, onClose (Escape, X, the dim ground);
 * onBack: a Back arrow when the dialog was opened from another view; tone "gold" for a main action; the
 * first field inside gets the focus. titleData, rename: as on a Window, for a dialog about one thing whose name is its title.
 */
export function Dialog({ id, title, titleData, rename, tone, reading, onBack, onClose, children, ...rest }) {
  const self = useRef(null);
  useOverlayFocus(self);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const el = self.current;
    // Escape closes the dialog, unless a popover opened inside it is open: that one closes first
    const escape = (e) => {
      if (e.key !== "Escape" || document.querySelector("[data-k-pop]") || e.target.closest?.(foldEscapeTarget)) return;
      e.preventDefault(); e.stopPropagation(); close.current && close.current();
    };
    document.addEventListener("keydown", escape, true);
    const first = el && (el.querySelector('[data-focus-first]') || el.querySelector("input, select, textarea, button.k-btn, [data-k-close]"));
    const frame = requestAnimationFrame(() => { if (first) first.focus(); });
    return () => { document.removeEventListener("keydown", escape, true); cancelAnimationFrame(frame); };
  }, []);
  return createPortal(
    <div ref={self} className="k-dialog" data-k-overlay="dialog" role="presentation" data-k-dialog={id} data-k-reading={reading || undefined} onPointerDown={(e) => { if (e.target === e.currentTarget && close.current) close.current(); }} {...passProps(rest)}>
      <div data-k-notice-place="" />
      <Window id={id} title={title} titleData={titleData} rename={rename} tone={tone} movable={false} onBack={onBack} onClose={onClose} overlay="dialog" role="dialog" aria-modal="true">{children}</Window>
    </div>, document.body);
}

/** A key-value row. */
export function KeyValue({ label, children, ...rest }) {
  return (
    <div className="k-kv" {...passProps(rest)}>
      <span className="k-kv__key">{label}</span>
      <span className="k-kv__value">{children}</span>
    </div>
  );
}

/** The small trend line. values: numbers; label: what it shows, for screen readers. */
export function Spark({ values, label }) {
  const ref = useRef(null);
  const key = (values || []).join(",");
  useEffect(() => (ref.current ? watchSpark(ref.current, values) : undefined), [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return <canvas ref={ref} className="k-spark" role="img" aria-label={label} />;
}
