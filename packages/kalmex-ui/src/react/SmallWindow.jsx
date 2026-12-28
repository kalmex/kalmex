// The parts of a small window about one thing (a task, a question): its head is the Dialog's own (`titleData`, `rename`),
// its choices are controls in rows, and its foot has a quiet way out at one end and the one main button at the other.
//   <Dialog title={task.title} titleData="person" rename={{ label, onRename }} onClose>
//     <Stack><ValueLine/><DayRow/><HourRow/><SwitchRow/><WindowFoot/></Stack>
import { useEffect, useId, useRef, useState } from "react";
import { Button, Data, Icon, passProps } from "./parts.jsx";
import { useEscapeFirst } from "./overlay-escape.js";

/** One press on a row of the same small things: Tab goes in and out, the arrows walk, and nothing is chosen by walking. */
function walk(event) {
  const go = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1, Home: -Infinity, End: Infinity }[event.key];
  if (!go || event.ctrlKey || event.metaKey || event.altKey) return;
  const all = [...event.currentTarget.querySelectorAll("button:not(:disabled)")];
  const turned = /Left|Right/.test(event.key) && getComputedStyle(event.currentTarget).direction === "rtl" ? -go : go;
  event.preventDefault();
  all[Math.max(0, Math.min(all.length - 1, all.indexOf(event.target) + turned))]?.focus();
}
const stop = (items, value) => Math.max(0, items.findIndex((item) => item.value === value));

/** A row of days. days: [{ value, name: "Sun", number: 27, label: the whole day for screen readers, today }].
 *  first: a window that opens starts at the chosen day. */
export function DayRow({ label, days, value, onPick, first, disabled, ...rest }) {
  return (
    <div className="k-days" role="toolbar" aria-label={label} onKeyDown={walk} {...passProps(rest)}>
      {days.map((day, i) => (
        <button key={day.value} type="button" className="k-day" data-k-inner="control" data-day={day.value} data-line-data="business" aria-label={day.label} aria-pressed={day.value === value}
          aria-current={day.today ? "date" : undefined} tabIndex={i === stop(days, value) ? 0 : -1} data-focus-first={first && i === stop(days, value) ? "" : undefined} disabled={disabled} onClick={() => onPick(day.value)}>
          <Data of="business" part="k-day__name">{day.name}</Data><Data of="business" part="k-day__number">{day.number}</Data>
        </button>
      ))}
    </div>
  );
}

/** A row of hours. hours: [{ value, name: "10", label, taken }]. A press on the chosen one takes it off: onPick(null).
 *  taken: something stands there already (hatched); it can still be chosen. */
export function HourRow({ label, hours, value, onPick, disabled, ...rest }) {
  return (
    <div className="k-hours" role="toolbar" aria-label={label} onKeyDown={walk} {...passProps(rest)}>
      {hours.map((hour, i) => (
        <button key={hour.value} type="button" className="k-hour" data-k-inner="control" data-hour-choice={hour.value} aria-label={hour.label} aria-pressed={hour.value === value}
          data-taken={hour.taken || undefined} tabIndex={i === stop(hours, value) ? 0 : -1} disabled={disabled}
          onClick={() => onPick(hour.value === value ? null : hour.value)}>
          <span className="k-hour__box" /><Data of="business">{hour.name}</Data>
        </button>
      ))}
    </div>
  );
}

/** A value said in one line; a press on it opens its exact fields (children) under it. note: one short word at its end. */
export function ValueLine({ value, label, open, onToggle, note, children, ...rest }) {
  const press = useRef(null);
  const was = useRef(false);
  useEscapeFirst(!!open, () => onToggle(false));
  useEffect(() => {
    // the fields are gone, and the keyboard with them: back on the line
    if (was.current && !open && (!document.activeElement || document.activeElement === document.body)) press.current?.focus();
    was.current = !!open;
  }, [open]);
  return (
    <div className="k-valueline" {...passProps(rest)}>
      <div className="k-valueline__head">
        <button ref={press} type="button" className="k-valueline__press" data-k-inner="control" title={label} aria-expanded={!!open} onClick={() => onToggle(!open)}>{value}</button>
        {note ? <span className="k-rownote" role="status">{note}</span> : null}
      </div>
      {open ? <div className="k-valueline__fields">{children}</div> : null}
    </div>
  );
}

/** On or off, at once. The whole row is the press. note: one short word or a link beside it. Without `onChange` there is no
 *  switch, only the word (`label`) and what leads to it (`note`). aria-disabled keeps it in reach of the keyboard. */
export function SwitchRow({ label, checked, onChange, disabled, note, ...rest }) {
  return (
    <div className="k-switchrow" {...passProps(rest)}>
      <span className="k-switchrow__label" aria-hidden={onChange ? true : undefined}>{label}</span>
      <span className="k-switchrow__note" role="status">{note}</span>
      {onChange ? (
        <button type="button" role="switch" className="k-switch" data-k-inner="control" aria-label={label} aria-checked={!!checked} aria-disabled={disabled || undefined}
          onClick={() => { if (!disabled) onChange(!checked); }}>
          <span className="k-switch__track"><span className="k-switch__knob" /></span>
        </button>
      ) : null}
    </div>
  );
}

/** A quiet press: words or a mark with no frame, for the way out beside the one main button. */
export function QuietButton({ icon, label, children, onClick, ...rest }) {
  return (
    <button type="button" className="k-quiet" data-k-inner="control" aria-label={label} title={children ? undefined : label} onClick={onClick} {...passProps(rest)}>
      {icon ? <Icon name={icon} /> : null}{children}
    </button>
  );
}

/**
 * The foot of a small window: at its start the quiet way out, at its end the one main button (children).
 * remove: a bin that asks in its own place before anything happens: { label, text (words beside the bin), ask, yes, no, onConfirm, disabled }. The
 * answer that removes stands at the other end, so a double press on the bin never gives it.
 * away: any other quiet way out (a QuietButton), in place of the bin. plain: no line above it, for a row of a list.
 */
export function WindowFoot({ remove, away, plain, children, ...rest }) {
  const [asked, setAsking] = useState(false);
  const asking = asked && !!remove;          // what was removed is gone before the question is: nothing is asked about it any more
  const foot = useRef(null);
  const question = useId();
  const moved = useRef(false);
  const ask = (on) => { moved.current = true; setAsking(on); };
  useEscapeFirst(asking, () => ask(false));
  useEffect(() => { if (moved.current) foot.current?.querySelector(".k-quiet")?.focus(); }, [asking]);
  return (
    <footer ref={foot} role="none" className={plain ? "k-wfoot k-wfoot--plain" : "k-wfoot"} {...passProps(rest)}>
      <div className="k-wfoot__away">
        {asking ? <><span className="k-wfoot__ask" id={question}>{remove.ask}</span><QuietButton aria-describedby={question} disabled={remove.disabled} onClick={() => ask(false)}>{remove.no}</QuietButton></>
          : remove ? <QuietButton icon="trash" label={remove.label} disabled={remove.disabled} onClick={() => ask(true)}>{remove.text}</QuietButton> : away}
      </div>
      <div className="k-wfoot__end">
        {asking ? <Button variant="main" disabled={remove.disabled} onClick={remove.onConfirm}>{remove.yes}</Button> : children}
      </div>
    </footer>
  );
}

/**
 * A guide: what a person does outside Kalmex, step by step, with the thing each step needs right under it (the link, the text to
 * copy, the field for what they bring back). One text says one press; **the word on the button there** stands between two stars.
 *   <Guide><GuideStep text="Press **Continue**."><Button/></GuideStep></Guide>
 */
export function Guide({ children, ...rest }) { return <ol className="k-guide" {...passProps(rest)}>{children}</ol>; }
export function GuideStep({ text, children, ...rest }) {
  return (
    <li className="k-guide__step" {...passProps(rest)}>
      <p className="k-guide__text">{String(text).split("**").map((part, i) => (i % 2 ? <b key={i}>{part}</b> : part))}</p>
      {children ? <div className="k-guide__ctl">{children}</div> : null}
    </li>
  );
}
/** A text to take along, with its Copy beside it. */
export function GuideCopy({ children, action, ...rest }) { return <div className="k-guide__copy" {...passProps(rest)}>{children}{action}</div>; }

/**
 * One of several, as rows: the whole row is pressed and the chosen one has the golden ring. Never a row of equal buttons (owner, 24 and
 * 27 Dec 2026). `on` left out: the press itself is the answer, and the row says so with its arrow. note: a second, smaller line; it can
 * be somebody else's words (the title of a mail), so it describes the row and is never part of its name.
 *   <Picks label="Which one?"><Pick on={..} onClick={..}>Monday</Pick></Picks>
 */
export function Picks({ label, children, ...rest }) { return <div className="k-picks" role="group" aria-label={label} {...passProps(rest)}>{children}</div>; }
export function Pick({ on, note, children, onClick, ...rest }) {
  const id = useId();
  const named = note && !rest["aria-label"] ? { "aria-labelledby": id, "aria-describedby": `${id}n` } : {};
  return (
    <button type="button" className="k-pick" data-k-inner="control" aria-pressed={on === undefined ? undefined : !!on} onClick={onClick} {...named} {...passProps(rest)}>
      {on === undefined ? null : <i className="k-pick__ring" data-k-inner="mark" aria-hidden="true" />}
      <span className="k-pick__text"><span id={id}>{children}</span>{note ? <small id={`${id}n`}>{note}</small> : null}</span>
      {on === undefined ? <Icon name="forward" /> : null}
    </button>
  );
}

/** Views or states to switch between, joined in one bar; `tabs`: it switches what stands below it. */
export function Segments({ label, tabs, children, ...rest }) { return <div className="k-segments" role={tabs ? "tablist" : "group"} aria-label={label} {...passProps(rest)}>{children}</div>; }
export function Segment({ on, tab, children, onClick, ...rest }) {
  return <button type="button" className="k-segment" data-k-inner="control" {...(tab ? { role: "tab", "aria-selected": !!on } : { "aria-pressed": !!on })} onClick={onClick} {...passProps(rest)}>{children}</button>;
}
