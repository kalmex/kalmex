// One exchange of a conversation (S28 - CHAT-EXCHANGE-WINDOW, owner's design session of 6 Dec): ONE glass window per
// question and its answer. The question is the window's title on the start side, two lines at most (a longer question
// is a control: a tap or Enter shows all of it). Only the saved document gets its own frame in the answer.
// The foot holds the model and cost.
import React, { useId, useLayoutEffect, useRef, useState } from "react";
import { ExchangeArea, Icon, passProps } from "./parts.jsx";

const layoutEffect = typeof window === "undefined" ? () => {} : useLayoutEffect;

/** The plain line between the two speakers. */
export const ExchangeLine = () => <hr className="k-exchange__divider" aria-hidden="true" />;

/** The same line while work runs: its real steps so far as pieces of one bar (state "done", "running" or "waiting"; with
 *  none yet, one piece that runs, or `still`: it waits). A press on the bar opens the steps; the square at its end stops
 *  the work. `said`: how the work stands, for a screen reader only. */
export function ExchangeSteps({ steps = [], still, label, about, said, onOpen, stop, ...rest }) {
  return (
    <div className="k-exchange__line" {...passProps(rest)}>
      <span className="k-sr-only" role="status">{said}</span>
      <button type="button" className="k-exchange__steps" aria-label={label} title={label} aria-description={about}
        data-testid={rest["data-steps-id"]} onClick={onOpen}>
        {(steps.length ? steps : [{ n: 0, state: still ? "still" : "running" }]).map((step) => <i key={step.n} data-state={step.state} data-k-inner="mark" />)}
      </button>
      {stop ? <button type="button" className="k-exchange__stop" aria-label={stop.label} title={stop.label} aria-description={about}
        data-testid={stop.id} disabled={!!stop.disabled} onClick={stop.onPress}><Icon name="stop" /></button> : null}
    </div>
  );
}

/** question: the person's words as an element (the caller draws them through `Data of="person"`); tone "gold": an
 *  approval or a plan in it waits for a decision (gold is pending approval only); line: what stands between the two
 *  speakers in place of the plain line (ExchangeSteps); foot: the foot's parts. */
export function Exchange({ question, tone, foot, person, picture, speaker, orb, writing, tools, marks, line, children, ...rest }) {
  const text = useRef(null);
  const [long, setLong] = useState(false);       // the question needs more than two lines
  const [whole, setWhole] = useState(false);     // the whole question is shown
  const own = useId();
  const id = (typeof rest.id === "string" && rest.id ? rest.id : own) + "-q";   // stable when the window has its own id
  layoutEffect(() => {
    const el = text.current;
    if (!el || whole) return undefined;
    const measure = () => {
      if (el === text.current && el.clientHeight) setLong(el.scrollHeight > el.clientHeight + 1);
    };
    measure();
    if (typeof ResizeObserver !== "function") return undefined;
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    return () => watch.disconnect();
  }, [question, whole, long]);
  // the question may end in "..." after two lines: the whole is one tap away (the kit's mark for such a text)
  const words = <span ref={text} className="k-exchange__q-text" data-k-truncate="">{question}</span>;
  return (
    <article className={"k-glass k-exchange" + (tone === "gold" ? " k-glass--gold" : "")} aria-labelledby={id}
      data-k-exchange="" {...passProps(rest)}>
      <header className="k-exchange__user">
        {picture}
        <h2 className="k-exchange__q" id={id}>
          <span className="k-sr-only k-exchange__person">{person}</span>
          {long || whole
            ? <button type="button" className="k-exchange__more" aria-expanded={whole ? "true" : "false"}
                onClick={() => setWhole((v) => !v)}>{words}</button>
            : words}
        </h2>
      </header>
      {marks}
      {speaker ? <>
        {line ? <div className="k-exchange__lines">{line}</div> : <ExchangeLine />}
        <div className="k-exchange__reply">
          <span className="k-exchange__ring" data-k-inner="mark"><img alt="" src={orb} data-k-inner="image" className="k-exchange__orb" data-writing={writing || undefined} /></span>
          <div className="k-exchange__heading">
            <span translate="no" className="k-exchange__speaker">{speaker}</span>
            <ExchangeArea.Provider value="tools">{tools}</ExchangeArea.Provider>
          </div>
        </div>
      </> : null}
      <div className="k-exchange__body"><ExchangeArea.Provider value="body">{children}</ExchangeArea.Provider></div>
      {foot ? <footer className="k-exchange__foot">{foot}</footer> : null}
    </article>
  );
}

/** One kind of answer inside an exchange (kind: "words", "ask", "failed", "progress", ...): a group in the body (not a
 *  landmark: two asks in one chat may share a name),
 *  never a frame. The "ask" kind (an approval, a plan, a Continue) carries the gold start rule. */
export function ExchangePart({ kind, children, ...rest }) {
  return <div className="k-exchange__part" role="group" data-k-part={kind} {...passProps(rest)}>{children}</div>;
}

/** A document in an answer (a report, a long work result): its title, its first lines (three at most), and its
 *  actions (Open, Copy, PDF, Share). */
export function DocCard({ title, lines, actions, open, ...rest }) {
  const head = <>
      <h3 className="k-doccard__title">{title}</h3>
      {/* its first lines, three at most: the whole document is one press away, so they may be cut (the kit's mark) */}
      {lines ? <div className="k-doccard__lines" data-k-truncate="">{lines}</div> : null}
  </>;
  return (
    <section className="k-doccard" data-k-inner="document" {...passProps(rest)}>
      {/* open: { onClick, disabled, ... }: the head itself opens the document, no button of its own */}
      {open ? <div role="button" tabIndex={open.disabled ? -1 : 0} className="k-doccard__open" data-k-inner="control" aria-disabled={open.disabled || undefined}
        onClick={open.disabled ? undefined : open.onClick} onKeyDown={(e) => { if ((e.key === "Enter" || e.key === " ") && !open.disabled) { e.preventDefault(); open.onClick(); } }}
        {...passProps(open)}>{head}</div> : head}
      {actions ? <div className="k-doccard__actions">{actions}</div> : null}
    </section>
  );
}
