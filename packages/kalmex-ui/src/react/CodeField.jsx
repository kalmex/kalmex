// The one field for a 6-digit code (an authenticator app's, or the one sent by e-mail). One real input lies over
// six drawn boxes, so the phone's suggestion, password managers, pasting and screen readers meet an ordinary text
// field. There is no button: the sixth digit sends it.
import React, { useLayoutEffect, useEffect, useRef, useState } from "react";
import { Data, passProps } from "./parts.jsx";
import { useKalmexT } from "./KalmexProvider.jsx";

const LENGTH = 6;
const digitsOf = (text) => String(text).replace(/\D/g, "").slice(0, LENGTH);

/**
 * label is required (screen readers). onCode(code) is called once the six digits are in. Return true when the code
 * was accepted (the field keeps it and keeps saying it checks, until the screen moves on); anything else clears the
 * boxes and puts the cursor back, so typing again tries again. The screen says in words why it was refused.
 */
export function CodeField({ label, onCode, autoFocus, ...rest }) {
  if (!label) throw new Error("Kalmex CodeField needs a label");
  const t = useKalmexT();
  const [value, setValue] = useState("");
  const [at, setAt] = useState(0);             // the box the next digit goes to
  const [focused, setFocused] = useState(false);
  const [checking, setChecking] = useState(false);
  const input = useRef(null);
  const sending = useRef(false);
  const refused = useRef(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  async function send(code) {
    if (sending.current) return;
    sending.current = true;
    setChecking(true);
    let accepted = false;
    try {
      accepted = (await onCode(code)) === true;
    } finally {
      if (!accepted && alive.current) {
        sending.current = false;
        setChecking(false);
        setValue("");
        setAt(0);
        refused.current = true;
      }
    }
  }
  // after a refused code the cursor goes back into the boxes
  useEffect(() => {
    if (checking || !refused.current) return;
    refused.current = false;
    input.current?.focus?.();
  }, [checking]);
  function take(next, cursor = next.length) {
    if (sending.current) return;
    setValue(next);
    setAt(Math.min(cursor, LENGTH - 1));
    if (next.length === LENGTH) send(next);
  }
  // a filled box is selected, so the next digit replaces it
  useLayoutEffect(() => {
    const el = input.current;
    if (!focused || !el?.setSelectionRange) return;
    const start = Math.min(at, value.length);
    el.setSelectionRange(start, Math.min(start + 1, value.length));
  }, [at, value, focused]);

  function keys(e) {
    const move = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: value.length }[e.key];
    if (move !== undefined) {
      e.preventDefault();
      setAt(Math.max(0, Math.min(move, value.length, LENGTH - 1)));
    } else if (e.key === "Backspace" && !sending.current) {
      e.preventDefault();
      const gone = at < value.length ? at : value.length - 1;
      if (gone < 0) return;
      setValue(value.slice(0, gone) + value.slice(gone + 1));
      setAt(Math.max(0, gone - 1 + (gone === value.length - 1 ? 1 : 0)));
    }
  }
  // "123 456" and "123-456" are whole codes too (no length limit on the input, which would cut them first). A whole
  // code replaces what was typed; the browser does the pasting itself.
  function paste(e) {
    if (digitsOf(e.clipboardData.getData("text")).length === LENGTH) e.currentTarget.select();
  }
  // the input's own text is invisible, so a press goes to the box under the pointer
  function press(e) {
    const box = e.currentTarget.getBoundingClientRect();
    if (!box.width) return;
    e.preventDefault();
    const hit = Math.floor(((e.clientX - box.left) / box.width) * LENGTH);
    e.currentTarget.focus();
    setAt(Math.max(0, Math.min(hit, value.length, LENGTH - 1)));
  }

  return (
    <div className="k-code" data-checking={checking ? "" : undefined}>
      <div className="k-code__row">
        {Array.from({ length: LENGTH }, (_, i) => (
          <span key={i} className="k-code__box" aria-hidden="true" data-active={focused && !checking && i === at ? "" : undefined}
            data-filled={i < value.length ? "" : undefined}>{value[i] ? <Data of="person">{value[i]}</Data> : null}</span>
        ))}
        <input ref={input} type="text" inputMode="numeric" autoComplete="one-time-code" name="one-time-code" spellCheck={false}
          autoCorrect="off" autoCapitalize="off" enterKeyHint="done" autoFocus={autoFocus} aria-label={label}
          aria-busy={checking ? "true" : undefined} readOnly={checking} value={value}
          onChange={(e) => take(digitsOf(e.target.value), e.target.selectionStart ?? undefined)}
          onKeyDown={keys} onPaste={paste} onPointerDown={press}
          onFocus={() => { setFocused(true); setAt(Math.min(value.length, LENGTH - 1)); }} onBlur={() => setFocused(false)}
          {...passProps(rest)} data-k-inner="control" />
      </div>
      <span className="k-hint k-code__state" role="status">{checking ? t("code.checking") : ""}</span>
    </div>
  );
}
