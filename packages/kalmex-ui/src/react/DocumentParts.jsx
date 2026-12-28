import React from 'react'
import { Icon, passProps } from './parts.jsx'
import { useKalmexT } from './KalmexProvider.jsx'
import { leavesApp } from '../js/sourceLinks.js'

export function ListLink({ href, onClick, title, meta, preview, ...rest }) {
  return <a className="k-list-link" href={href} onClick={onClick}
    onKeyDown={e => { if (e.key === ' ') { e.preventDefault(); e.currentTarget.click() } }} {...passProps(rest)}>
    <bdi className="k-list-link__title">{title}</bdi>
    <span className="k-list-link__meta">{meta}</span>
    {preview && <span className="k-list-link__preview">{preview}</span>}
  </a>
}
export function Document({ children, ...rest }) {
  return <article className="k-document" {...passProps(rest)}>{children}</article>
}

/** Every link of the app. The address decides: a page outside Kalmex opens in a new tab and shows a small arrow, a place
 *  inside Kalmex opens where the person is. No screen says it by hand. className: another look than a text link. */
export function DocumentLink({ href, onClick, className = 'k-link', children, ...rest }) {
  const t = useKalmexT()
  const out = leavesApp(href)
  return <a className={className} href={href} onClick={onClick} {...passProps(rest)}
    {...(out ? { target: '_blank', rel: 'noopener noreferrer' } : {})}>
    {children}{out ? <span className="k-link__out"><Icon name="open" /><span className="k-sr-only"> {t('link.newTab')}</span></span> : null}
  </a>
}
export function HistoryNav({ children }) {
  return <nav className="k-history-nav" data-k-bar="">{children}</nav>
}
