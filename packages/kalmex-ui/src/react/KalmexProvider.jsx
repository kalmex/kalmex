// The kit for React: wrap the app once. It follows the app's language and the person's device settings, frames every
// kit part, runs the travelling lights, and gives screens the toast.
import { createContext, useContext, useEffect, useMemo, useRef } from "react";
import { mountKit, createToast, createMessages } from "../js/index.js";

const KalmexContext = createContext(null);
const fallbackT = createMessages();

/** person: who is signed in; when that changes, a notice for the person before goes at once. messages: the kit's words. */
export function KalmexProvider({ person = "anon", lang = "en", messages, children }) {
  const t = useMemo(() => createMessages(messages || {}), [messages]);
  const notice = useRef(null);

  useEffect(() => {
    const stop = mountKit(lang);
    const toast = createToast({ t });
    notice.current = toast;
    return () => {
      toast.destroy();
      stop();
      notice.current = null;
    };
  }, [person, lang, t]);

  const value = useMemo(() => ({
    t,
    /** A short notice at the bottom of the screen. */
    toast(text, ms) { notice.current?.show(text, ms); },
    dismissToast() { notice.current?.hide(); },
  }), [t]);

  return <KalmexContext.Provider value={value}>{children}</KalmexContext.Provider>;
}

/** Kit services for a screen: { t, toast, dismissToast }. */
export function useKalmex() {
  const v = useContext(KalmexContext);
  if (!v) throw new Error("Kalmex kit: wrap the app in <KalmexProvider>.");
  return v;
}

/** The kit's words without requiring the provider, for parts rendered on their own. */
export function useKalmexT() {
  const v = useContext(KalmexContext);
  return v ? v.t : fallbackT;
}
