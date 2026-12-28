import { useEffect, useRef } from "react";

/** While something small is open inside a window (a name being typed, a question in its foot), Escape ends that and not
 *  the window: it is heard before the window hears it. */
export function useEscapeFirst(open, end) {
  const latest = useRef(end);
  latest.current = end;
  useEffect(() => {
    if (!open) return undefined;
    const escape = (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopImmediatePropagation();
      latest.current();
    };
    window.addEventListener("keydown", escape, true);
    return () => window.removeEventListener("keydown", escape, true);
  }, [open]);
}
