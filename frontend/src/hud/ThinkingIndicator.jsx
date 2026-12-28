import { useTranslation } from 'react-i18next'
import { c, a } from './tokens.js'

export default function ThinkingIndicator() {
  const { t } = useTranslation()
  return (
    <div role="status" data-hud="state-pill" title={t('hud.pill.thinkingHint')}
      style={{
        position: 'fixed', top: 'var(--hud-pill-top, 58px)', insetInline: 0, marginInline: 'auto', width: 'max-content',
        zIndex: 60, pointerEvents: 'none',
        display: 'flex', alignItems: 'center', gap: 7, padding: '5px 13px', borderRadius: 20,
        border: `1px solid ${a('cyan', 0x55 / 255)}`, background: c('pill-glass'), backdropFilter: 'blur(4px)',
      }}>
      <span style={{
        width: 7, height: 7, borderRadius: '50%', background: c('cyan'),
        boxShadow: `0 0 8px ${c('cyan')}`, animation: 'fadeInOut 1.1s ease infinite',
      }} />
      <span style={{
        fontSize: 10, letterSpacing: '0.16em', color: c('cyan'),
        fontFamily: 'var(--font-ui, monospace)',
      }}>{t('hud.pill.thinking')}</span>
    </div>
  )
}
