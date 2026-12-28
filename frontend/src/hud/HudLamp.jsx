// THE LAMP (top-left), copied from the current main screen's overview: the glowing filament with its
// sliding node and the OVERVIEW label, the glow cone, the clock and date, the greeting, the status
// lights, and (lamp on) the column of tiles that open each center: the open business first (it opens
// the Businesses window), then the command deck (the cards) and the tasks of the week.
//
// What changed: colors are kit settings; words come from the translation file; the clock and date
// follow the workspace's country; the greeting names the signed-in person (it named the owner); the
// owner-only parts are gone (the Tel Aviv weather, the "on this day" line, the local PC bridge light,
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { c, a, ah } from './tokens.js'
import { Data, DocumentLink } from '../lib/kit.js'

import { greeting } from './greeting.js'

const ACCENT = 'cyan'
// plain links, opened in a new tab; Kalmex sends nothing to either site
export const LINKS = [
  { key: 'instagram', href: 'https://www.instagram.com/reznikov_engineering/', label: 'hud.link.instagram' },
  { key: 'waitlist', href: 'https://kalmex.ai', label: 'hud.link.waitlist' },
]

// ---- tiny inline icons (stroke = currentColor), from the original ----
const svg = (children) => function Icon({ size = 15 }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{children}</svg>
}
export const ICON = {
  business: svg(<><path d="M4 21V5a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v16M15 9h4a1 1 0 0 1 1 1v11M8 8h3M8 12h3M8 16h3M3 21h18" /></>),
  deck: svg(<><rect x="3" y="3" width="8" height="8" rx="1.5" /><rect x="13" y="3" width="8" height="8" rx="1.5" /><rect x="3" y="13" width="8" height="8" rx="1.5" /><rect x="13" y="13" width="8" height="8" rx="1.5" /></>),
  tasks: svg(<><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M3 10h18M8 3v4M16 3v4M9 15l2 2 4-4" /></>),
}

function SystemStatus({ connected }) {
  const { t } = useTranslation()
  const color = connected ? c('green') : c('amber')
  const state = t(connected ? 'hud.status.connected' : 'hud.status.notConnected')
  return (
    <span data-hud="status-kalmex" title={state} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
      <span data-k-signal="" style={{ width: 7, height: 7, borderRadius: '50%', background: color, boxShadow: `0 0 7px ${color}` }} />
      <span style={{ fontSize: 9.5, letterSpacing: '0.12em', fontFamily: 'var(--font-ui)', color: a('fg', 0.5) }}>{t('hud.status.kalmex')}</span>
      <span className="hud-sr">{state}</span>
    </span>
  )
}

function AmbientWidgets({ name, formats, connected, notice }) {
  const { t } = useTranslation()
  const [now, setNow] = useState(new Date())
  useEffect(() => { const id = setInterval(() => setNow(new Date()), 30000); return () => clearInterval(id) }, [])
  const time = formats.time(now)
  const date = formats.weekdayDate(now)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16, maxWidth: 'calc(100vw - 28px)' }}>
      <div style={{ display: 'flex', alignItems: 'flex-end', gap: 28, flexWrap: 'wrap' }}>
        <div>
          <div data-hud="clock" style={{ fontFamily: 'var(--font-ui)', fontSize: 34, fontWeight: 300, letterSpacing: '0.04em', color: c('text'), lineHeight: 1, textShadow: `0 0 22px ${ah(ACCENT, '33')}` }}><Data of="business">{time}</Data></div>
          <div data-hud="date" style={{ fontFamily: 'var(--font-ui)', fontSize: 10.5, letterSpacing: '0.2em', color: a('fg', 0.42), marginTop: 4, textTransform: 'uppercase' }}><Data of="business">{date}</Data></div>
        </div>
      </div>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 28, flexWrap: 'wrap' }}>
        <div data-hud="greeting" className="k-greeting">
          {greeting(t, now, name)}
        </div>
      </div>
      <SystemStatus connected={connected} />
      {notice ? <AiLine notice={notice} /> : null}
    </div>
  )
}

/** The AI line of the Overview panel (S10.33 E3): what is wrong with the AI, in words, with the one button that fixes it.*/
export function AiLine({ notice }) {
  return (
    <div data-testid="ai-line" data-ai-state={notice.state} role="status"
      style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', maxWidth: 360 }}>
      <span style={{ fontSize: 11.5, fontFamily: 'var(--font-ui)', color: c('amber'), lineHeight: 1.35 }}>{notice.text}</span>
      {notice.action ? <button type="button" data-testid="ai-line-button" className="hud-tile" onClick={notice.onAction}
        style={{ padding: '5px 12px', borderRadius: 8, fontSize: 11, fontFamily: 'var(--font-ui)', cursor: 'pointer', color: a('fg', 0.9),
          background: c('tile-bg'), border: `1px solid ${ah(ACCENT, '88')}` }}>{notice.action}</button> : null}
    </div>
  )
}

/**
 * The lamp. chatOpen: in chat the lamp shows only its filament unless opened.
 * tiles: [{ key, label, icon, pressed }]; onTile(key). lines: a node drawn under the tiles (hud/ActionLines.jsx).
 */
export default function HudLamp({ chatOpen = false, name, formats, connected, tiles = [], onTile, lines = null, notice = null }) {
  const { t } = useTranslation()
  const [userOpen, setUserOpen] = useState(true)   // the Overview list (the business first, then the deck) shows at once
  const [chatHidden, setChatHidden] = useState(true)  // the conversation home starts with the bar off in chat
  const open = chatOpen ? !chatHidden : userOpen
  const toggleLamp = () => (chatOpen ? setChatHidden(h => !h) : setUserOpen(o => !o))
  const showAmbient = chatOpen ? open : true

  const renderTile = (s) => {
    const Icon = s.icon
    return (
      <button key={s.key} type="button" data-testid={s.testid || `tile-${s.key}`} aria-label={s.aria || s.label} className="hud-tile"
        aria-haspopup={s.popup ? 'dialog' : undefined} aria-expanded={s.popup ? (s.pressed ? 'true' : 'false') : undefined}
        onClick={() => onTile && onTile(s.key)}
        style={{
          display: 'flex', alignItems: 'center', gap: 11, padding: 'var(--hud-tile-pad) 14px',
          '--hud-tile-bg': c('tile-bg'), '--hud-tile-border': ah(ACCENT, '2a'),
          '--hud-tile-hover-border': ah(ACCENT, '88'), '--hud-tile-hover-bg': ah(ACCENT, '1a'),
          borderRadius: 10, cursor: 'pointer', textAlign: 'start',
          backdropFilter: 'blur(8px)', transition: 'all .2s',
        }}
      >
        <span style={{ display: 'flex', color: c(ACCENT) }}><Icon size={16} /></span>
        <span style={{ flex: 1, fontSize: 11.5, letterSpacing: '0.05em', fontFamily: 'var(--font-ui)', color: a('fg', 0.85), lineHeight: 1.2 }}>{s.label}</span>
      </button>
    )
  }

  return (
    <div data-hud="lamp" className="hud-lamp" style={{ '--hud-filament-length': open ? '580px' : '380px' }}>
      {/* downward glow cone - covers the whole lit panel */}
      <div style={{
        position: 'absolute', top: 14, insetInlineStart: 8, width: 'min(600px, 100% - 16px)', height: 260, pointerEvents: 'none',
        background: `radial-gradient(ellipse 48% 70% at 46% 0%, ${ah(ACCENT, open ? '66' : '30')}, ${ah(ACCENT, '0a')} 46%, transparent 72%)`,
        filter: 'blur(10px)', transition: 'all .5s ease',
      }} />

      {/* filament line + sliding dot + click target */}
      <div onClick={toggleLamp} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggleLamp() } }}
        title={t('hud.overview')} data-testid="overview-lamp" role="button" tabIndex={0} aria-label={t('hud.overviewToggle')} aria-expanded={open}
        className="hud-overview">
        <div style={{
          position: 'absolute', top: 14, insetInlineStart: 8, width: 'var(--hud-filament-fit)', height: 2, borderRadius: 2,
          background: c('cyan-pale'),
          boxShadow: `0 0 10px ${c(ACCENT)}, 0 0 26px ${c(ACCENT)}${open ? ', 0 0 54px ' + c(ACCENT) : ''}`,
          transition: 'all .5s ease',
        }} />
        {/* the node that slides to the far end when the panel opens */}
        <div style={{
          position: 'absolute', top: 11, insetInlineStart: open ? 'var(--hud-filament-fit)' : 6, width: 8, height: 8, borderRadius: '50%',
          background: c('cyan-ice'), boxShadow: `0 0 10px ${c(ACCENT)}, 0 0 18px ${c(ACCENT)}`,
          transition: 'inset-inline-start .5s ease', pointerEvents: 'none',
        }} />
        <span style={{
          position: 'absolute', top: 20, insetInlineStart: 10, fontFamily: 'var(--font-ui)', fontSize: 9, letterSpacing: '0.34em',
          color: a('cyan-pale', open ? 0.9 : 0.5), transition: 'color .4s', whiteSpace: 'nowrap',
        }}>{t('hud.overview')}</span>
      </div>

      {/* ambient widgets - inside the lit panel (hidden when the bar is collapsed in chat) */}
      <div className="hud-lamp-content">
        {showAmbient && <div style={{ pointerEvents: 'auto', width: 'fit-content' }}>
          <AmbientWidgets name={name} formats={formats} connected={connected} notice={notice} />
        </div>}

        {/* ACTION PANEL (vertical, uniform color) - appears when the lamp is on; its 224 px width is the one hud.css
            keeps the centred windows clear of (--hud-lamp-clear) */}
        {open && (
          <div className="hud-tiles" style={{ width: 224, display: 'flex', flexDirection: 'column', animation: 'panelEntrance 0.22s ease-out', pointerEvents: 'auto' }}>
            {tiles.map(s => renderTile(s))}
            {/* plain links under the tiles; a very low window scrolls the panel (hud.css), so no row is ever cut */}
            <div className="hud-links" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {LINKS.map(l => (
                <DocumentLink key={l.key} href={l.href} data-testid={`link-${l.key}`} className="hud-tile hud-link">
                  {t(l.label)}
                </DocumentLink>
              ))}
            </div>
          </div>
        )}

        {/* the lines about what Kalmex did: shown with the lamp on or off, hidden when all are zero*/}
        {lines}
      </div>
    </div>
  )
}
