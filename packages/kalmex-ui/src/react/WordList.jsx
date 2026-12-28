import React, { useState } from "react";
import { Button, Cluster, Data, Field, Hint } from "./parts.jsx";

function append(words, additions, max) {
  const next = [...words];
  for (const item of additions) {
    if (next.length >= max) break;
    const word = item.trim();
    if (word && !next.includes(word)) next.push(word);
  }
  return next;
}

// Keep the form ready to submit even without blur. Until Enter or blur,
// show the last entry in the box instead of drawing its tag.
export function WordList({ label, value, onChange, max, hint, full, none, removeLabel, invalid }) {
  const [editing, setEditing] = useState(null);
  const words = editing?.base ?? value;
  const text = editing?.text ?? "";
  function type(next) {
    setEditing(next ? { base: words, text: next } : null);
    onChange(append(words, [next], max));
  }
  function paste(event) {
    const pasted = event.clipboardData.getData("text/plain");
    if (!/[,\r\n]/.test(pasted)) return;
    event.preventDefault();
    const { selectionStart, selectionEnd } = event.currentTarget;
    const combined = text.slice(0, selectionStart) + pasted + text.slice(selectionEnd);
    setEditing(null);
    onChange(append(words, combined.split(/[,\r\n]/), max));
  }
  return <>
    {words.length > 0 && <Cluster role="group" aria-label={label} data-word-list="">
      {words.map((word, i) => onChange
        ? <Button key={i} compact icon="close" aria-label={removeLabel(word)}
            onClick={() => onChange(value.filter((_, index) => index !== i))}><Data of="business">{word}</Data></Button>
        : <Data key={i} of="business">{word}</Data>)}
    </Cluster>}
    {!onChange ? !words.length && <Hint>{none}</Hint>
      : words.length >= max ? <Hint role="status">{full}</Hint>
      : <Field label={label} placeholder={hint} value={text} aria-invalid={invalid}
          onChange={e => type(e.target.value)} onPaste={paste} onBlur={() => setEditing(null)}
          onKeyDown={e => {
            if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
            e.preventDefault();
            setEditing(null);
          }} />}
  </>;
}
