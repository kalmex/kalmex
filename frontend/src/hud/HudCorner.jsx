// The HUD's corner controls, copied from the current main screen: the language (globe and code, the
// registry's switch; disabled with one language) and LOGOUT at the top, and at the
// bottom corner the chat menu (new / name / export / chats), the work launcher and the modes menu.
//
// What changed: every control is a kit part (icon buttons, menus in a glass panel), so the main screen's
// buttons are one family with the rest of the app (feedback item 29); words come from the translation
// file. Positions use logical sides (inset-inline-end), so a
// right-to-left language mirrors them; the anchors are the original's.
import { isRefusal } from '../shell/backend/refusal.js'
import { RefusalText } from '../shell/ui/refusal.jsx'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton, Menu, MenuItem, Popover } from '@kalmex/ui/react'
import { LanguageButton } from '../shell/ui/pieces.jsx'
import { WorkLauncher } from './work/WorkLauncher.jsx'

/** One foldable CHAT control: new chat, name, export. The list is a kit popover above its button, grown
 *  toward the screen's middle, always wholly on screen (feedback item 46). */
function ChatMenu({ onNew, onSave, onExport, onChats, exportMsg }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const trigger = useRef(null)
  const run = fn => () => { setOpen(false); fn() }
  return (
    <>
      <IconButton ref={trigger} icon="chat" data-testid="chat-menu-btn" label={t('hud.chatMenu.label')} title={t('hud.chatMenu.title')} aria-expanded={open}
        vanish={false} onClick={() => setOpen(o => !o)} />
      {open && (
        <Popover anchor={trigger.current} onClose={() => setOpen(false)} grow="start" label={t('hud.chatMenu.label')} data-hud="chat-menu">
          <Menu label={t('hud.chatMenu.label')}>
            <MenuItem icon="plus" data-testid="new-chat-btn" onClick={run(onNew)}>{t('hud.chatMenu.new')}</MenuItem>
            <MenuItem icon="save" data-testid="save-chat-btn" onClick={run(onSave)}>{t('hud.chatMenu.name')}</MenuItem>
            <MenuItem icon="copy" data-testid="export-chat-btn" onClick={run(onExport)}>{isRefusal(exportMsg) ? <RefusalText value={exportMsg} /> : exportMsg || t('hud.chatMenu.export')}</MenuItem>
            {/* the person's chats (S13's list, feature 4.1): open another one or start a new one*/}
            {onChats ? <MenuItem icon="chat" data-testid="chats-btn" onClick={run(onChats)}>{t('hud.chatMenu.chats')}</MenuItem> : null}
          </Menu>
        </Popover>
      )}
    </>
  )
}

/** The modes menu: a kit popover above the diamond button, sized to its rows, never past the screen's
 *  edge and never scrolling (feedback item 46). Each row is a compact kit row: the label, then its value
 *  or state at the end. */
export function ModeMenu({ wavesOn, onToggleWaves, onModel, flowOn, onToggleFlow }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const trigger = useRef(null)
  const onOff = (on) => (on ? t('hud.modes.on') : t('hud.modes.off'))
  return (
    <>
      <IconButton ref={trigger} icon="diamond" data-testid="orb-mode-toggle" label={t('hud.modes.label')} aria-expanded={open} title={t('hud.modes.label')}
        vanish={false} onClick={() => setOpen(o => !o)} />
      {open && (
        <Popover anchor={trigger.current} onClose={() => setOpen(false)} grow="start" label={t('hud.modes.label')} data-hud="modes-menu">
          <Menu label={t('hud.modes.label')}>
            <MenuItem icon="brain" data-testid="mode-brain" onClick={() => { setOpen(false); onModel?.(trigger.current) }}>{t('hud.modes.brain')}</MenuItem>
          </Menu>
          <Menu label={t('hud.modes.title')}>
            {onToggleWaves ? <MenuItem icon="waves" data-testid="mode-waves" pressed={wavesOn} note={onOff(wavesOn)}
              onClick={() => onToggleWaves()}>{t('hud.modes.waves')}</MenuItem> : null}
            {/* the flow chart of an answer (hud/flow): it stands in the chat, so it is offered there */}
            {onToggleFlow ? <MenuItem icon="share" data-testid="mode-flow" pressed={flowOn} note={onOff(flowOn)}
              onClick={() => { setOpen(false); onToggleFlow() }}>{t('hud.modes.flow')}</MenuItem> : null}
          </Menu>
        </Popover>
      )}
    </>
  )
}

export function HudTopCorner({ onLogout, saveLanguage }) {
  const { t } = useTranslation()
  return (
    <div data-hud="corner-top" className="hud-corner-top">
      <LanguageButton save={saveLanguage} />
      <IconButton icon="logout" data-testid="logout-btn" label={t('hud.logoutLabel')} title={t('hud.logout')} onClick={onLogout} />
    </div>
  )
}

export default function HudCorner({ chat, work, modes, main, starting, onCloseChat }) {
  const { t } = useTranslation()
  return (
    <>
      {/* One place enters and leaves the chat: the gold button. In the chat it is the X (Escape closes too) and the chat
          menu stands beside it.*/}
      {main ? null : <span data-hud="corner-bottom" style={{ position: 'fixed', insetInlineEnd: 192, bottom: 24, zIndex: 95, display: 'inline-flex' }}>
        <ChatMenu {...chat} />
      </span>}
      <span data-hud="corner-bottom" style={{ position: 'fixed', insetInlineEnd: 136, bottom: 24, zIndex: 95, display: 'inline-flex' }}>
        {main ? <IconButton icon="chat" data-testid="chat-menu-btn" data-hud="start-chat"
          label={t('hud.chatMenu.new')} title={t('hud.chatMenu.new')} vanish={false}
          disabled={starting} onClick={chat.onNew} /> : <IconButton icon="close" data-testid="chat-close" data-hud="close-chat" vanish={false}
            label={t('hud.chat.close')} title={t('hud.chat.closeTitle')} onClick={onCloseChat} />}
      </span>
      <span data-hud="corner-bottom" style={{ position: 'fixed', insetInlineEnd: 80, bottom: 24, zIndex: 95, display: 'inline-flex' }}>
        {/* the count is the work not finished yet, read from the registry's one read of work*/}
        <WorkLauncher open={!!work.open} onOpen={work.onOpen} />
      </span>
      <span data-hud="corner-bottom" style={{ position: 'fixed', insetInlineEnd: 24, bottom: 24, zIndex: 95, display: 'inline-flex' }}>
        <ModeMenu {...modes} />
      </span>
    </>
  )
}
