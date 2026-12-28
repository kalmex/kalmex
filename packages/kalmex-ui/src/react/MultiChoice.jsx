// A choice of several from a short list: the same closed control as Choice (the chosen values written out, an arrow),
// and a list in a popover under it where every row is a tick that a press turns on or off. The list stays open while
// the person ticks; Escape, a press outside or the control closes it. Arrow keys, Home and End move through the rows,
// Space or Enter ticks the row in focus. Built from the kit's own parts (Popover, Menu, MenuItem): no look of its own.
import React, { forwardRef, useRef, useState } from "react";
import { Data, Menu, MenuItem, Popover, Icon, passProps } from "./parts.jsx";
import { idPart } from "../js/index.js";

function firstRow(panel) {
  return panel.querySelector('[role="checkbox"][aria-checked="true"]') || panel.querySelector('[role="checkbox"]');
}

/**
 * label is required (screen readers). options: [{ value, label }]; value: the array of ticked values; onChange(next)
 * gets the new array, in the order of options. empty: the words shown when nothing is ticked. max: most that may be ticked
 * (the rest are listed and cannot be ticked until another is cleared).
 */
export const MultiChoice = forwardRef(function MultiChoice({ label, value = [], options = [], onChange, empty = "", max, disabled, ...rest }, ref) {
  if (!label) throw new Error("Kalmex MultiChoice needs a label");
  const own = useRef(null);
  const [open, setOpen] = useState(false);
  const setRef = (n) => { own.current = n; if (typeof ref === "function") ref(n); else if (ref) ref.current = n; };
  const listId = `k-multichoice-${idPart(label)}`;
  const ticked = options.filter((o) => value.includes(o.value));
  const toggle = (o) => {
    if (!onChange) return;
    const on = value.includes(o.value);
    if (!on && max && value.length >= max) return;
    onChange(options.filter((x) => (x.value === o.value ? !on : value.includes(x.value))).map((x) => x.value));
  };
  return (
    <div className="k-choice" data-open={open ? "true" : "false"} data-value={value.join(",")} data-many="" {...passProps(rest)}>
      <button ref={setRef} type="button" className="k k-choice__btn" data-k-inner="control" aria-label={label} aria-haspopup="dialog"
        aria-expanded={String(open)} aria-controls={open ? listId : undefined} disabled={disabled} onClick={() => setOpen((v) => !v)}>
        <span className="k-in" data-k-inner="control">
          <span className="k-choice__value">{ticked.length ? ticked.map((o, i) => <React.Fragment key={String(o.value)}>{i ? ", " : null}<Data of={o.data}>{o.label}</Data></React.Fragment>) : empty}</span>
          <span className="k-choice__turn" aria-hidden="true"><Icon name="down" /></span>
        </span>
      </button>
      {open ? (
        <Popover anchor={own.current} onClose={() => setOpen(false)} label={label} minWidth={Math.max(220, own.current ? own.current.offsetWidth : 0)} initialFocus={firstRow}>
          <div className="k-pop__list">
            <Menu label={label} id={listId}>
              {options.map((o) => {
                const on = value.includes(o.value);
                return (
                  <MenuItem key={String(o.value)} icon={on ? "check" : undefined} pressed={on} role="checkbox" aria-checked={on ? "true" : "false"}
                    aria-disabled={!on && max && value.length >= max ? "true" : undefined} onClick={() => toggle(o)} data-row={String(o.value)}>
                    <Data of={o.data}>{o.label}</Data>
                  </MenuItem>
                );
              })}
            </Menu>
          </div>
        </Popover>
      ) : null}
    </div>
  );
});
