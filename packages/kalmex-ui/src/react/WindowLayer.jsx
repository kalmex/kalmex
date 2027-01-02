import { useLayoutEffect, useRef } from 'react';
import { passProps, useOverlayFocus } from './parts.jsx';

/**
 * Windows opened over a full screen page (Businesses, Team, Settings ...): one centered column on a dimmed
 * ground, as wide as their forms need, never a narrow strip at the edge.
 */
export function WindowLayer({ children, ...rest }) {
  const self = useRef(null);
  useOverlayFocus(self);
  useLayoutEffect(() => {
    const el = self.current;
    if (!el) return undefined;
    const name = () => {
      const title = el.querySelector('.k-win')?.getAttribute('aria-labelledby');
      if (title && el.getAttribute('aria-labelledby') !== title) el.setAttribute('aria-labelledby', title);
    };
    name();
    const observer = new MutationObserver(name);
    observer.observe(el, { subtree: true, childList: true, attributes: true, attributeFilter: ['aria-labelledby'] });
    return () => observer.disconnect();
  }, []);
  return <div ref={self} className="k-layer" role="dialog" aria-modal="true" data-k-layer="" {...passProps(rest)}><div className="k-layer__col">{children}</div></div>;
}
