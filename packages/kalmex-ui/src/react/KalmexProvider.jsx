// The kit for React: wrap the app once. It applies the person's accessibility settings, frames every
// kit part, runs the travelling lights, and gives screens the toast, captions and settings.
import React, { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import { mountKit, createToast, createCaptions, createMessages } from "../js/index.js";

const KalmexContext = createContext(null);
const fallbackT = createMessages();

export function KalmexProvider({ person = "anon", messages, storage, children }) {
  const t = useMemo(() => createMessages(messages || {}), [messages]);
  const [prefs, setPrefsState] = useState(null);
  const live = useRef(null);

  useEffect(() => {
    const kit = mountKit({ person, storage });
    const toast = createToast({ t });
    const captions = createCaptions({ t });
    live.current = { kit, toast, captions };
    setPrefsState(kit.prefs);
    return () => {
      toast.destroy();
      captions.destroy();
      kit.destroy();
      live.current = null;
    };
  }, [person, storage, t]);

  const value = useMemo(() => ({
    t,
    person,
    prefs,
    /** Change the person's settings (text size, calm, motion, captions, lang, dir); saved per person. */
    setPrefs(patch) {
      const l = live.current;
      if (!l) return;
      l.kit.setPrefs(patch);
      setPrefsState(l.kit.prefs);
    },
    /** A short notice at the bottom of the screen. */
    dismissToast() { live.current?.toast.hide(); },
    toast(text, ms) { if (live.current) live.current.toast.show(text, ms); },
    /** Write on screen what Kalmex says (captions). */
    say(text, opts) { if (live.current) live.current.captions.say(text, opts); },
    /** Re-read every kit setting after tokens.css changed while the page is open. */
    refresh() { if (live.current) live.current.kit.refresh(); }
  }), [t, person, prefs]);

  return <KalmexContext.Provider value={value}>{children}</KalmexContext.Provider>;
}

/** Kit services for a screen: { t, person, prefs, setPrefs, toast, say, refresh }. */
export function useKalmex() {
  const v = useContext(KalmexContext);
  if (!v) throw new Error("Kalmex kit: wrap the app in <KalmexProvider>.");
  return v;
}

/** Messages (language pack) without requiring the provider, for parts rendered on their own. */
export function useKalmexT() {
  const v = useContext(KalmexContext);
  return v ? v.t : fallbackT;
}
