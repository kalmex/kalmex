// Small shell pieces, built only from kit parts (no class names, no styles).
import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Outlet } from 'react-router-dom'
import { Data, Page, Section, Label, Hint, List, Button, Cluster, Choice, FormRow, Stack, StageBackground, Icon, Menu, MenuItem, Popover } from '@kalmex/ui/react'
import { enabledLanguages, languageOf, saveLanguage } from '../i18n/index.js'
import { entranceArmed } from '../../hud/entrance/entrance.js'

/** Every language choice of the app, as one kit form row (the registry, feedback item 47). With two or more
 *  enabled languages it is the kit's Choice of them. With one it still shows, so people see where the
 *  language is chosen: the current language with the globe, in the kit's disabled look (aria-disabled: it
 *  never opens but stays focusable), and the note "More languages coming soon" under it, which the control
 *  names for screen readers. note: the row's own note, kept before that line. */
export function LanguageChoice({ label, value, onChange, disabled, note, showSoon = true, ...rest }) {
  const { t } = useTranslation()
  const noteId = useId()
  const languages = enabledLanguages()
  const options = languages.map((l) => ({ value: l.code, label: l.native, lang: l.code, dir: l.dir, words: l.code }))
  if (languages.length > 1) {
    return (
      <FormRow label={label} note={note} {...rest}>
        <Choice label={label} value={value} options={options} onChange={onChange} disabled={disabled} icon="globe" data-language-switch="" />
      </FormRow>
    )
  }
  const now = languageOf(value) || languages[0]
  const shown = now ? [{ value, label: now.native, lang: now.code, dir: now.dir }] : []
  const soon = showSoon ? t('app.languageSoon') : null
  const help = note && soon ? `${note} ${soon}` : note || soon
  return (
    <FormRow label={label} note={help} noteId={noteId} data-language-soon={soon ? '' : undefined} {...rest}>
      <Choice label={t('app.languageNow', { label, language: now ? now.native : value })} value={value} options={shown} icon="globe"
        aria-disabled="true" aria-describedby={help ? noteId : undefined} data-language-switch="" />
    </FormRow>
  )
}

/** The person's own language of the app (LanguageChoice). The choice is kept in this browser and, when
 *  `save` is given (a signed-in person), with the person, so it follows them to every business. */
export function LanguageSwitch({ save }) {
  const { t, i18n } = useTranslation()
  const current = String(i18n.language || '').split('-')[0]
  const change = (code) => {
    if (code === current) return
    saveLanguage(code); i18n.changeLanguage(code)
    if (save) save(code).catch(() => {})
  }
  return <LanguageChoice label={t('app.language')} value={current} onChange={change} data-language-choice="" />
}

/** The person's own language as a compact corner button (the desktop HUD, next to Log out): the globe and
 *  the language's code. With two or more enabled languages it opens a menu of them (the registry switch that
 *  replaces the old EN/HE toggle of feedback item 45). With one it is the kit's disabled look (aria-disabled,
 *  still focusable) and, when focused or pressed, shows a small note "More languages coming soon" in a kit
 *  popover on its own row, before it (in the empty top bar, never over a window; visible text, not a hover
 *  tooltip; Escape or a click outside closes it). */
export function LanguageButton({ save }) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState(false)
  const anchor = useRef(null)
  const languages = enabledLanguages()
  const current = String(i18n.language || '').split('-')[0]
  const now = languageOf(current) || languages[0]
  // the language's short name, from its own words file (EN, HE)
  const code = t('language.code')
  const one = languages.length < 2
  const name = now ? now.native : current
  const change = (lang) => {
    setOpen(false)
    if (lang === current) return
    saveLanguage(lang); i18n.changeLanguage(lang)
    if (save) save(lang).catch(() => {})
  }
  if (one) {
    return (
      <>
        <Button ref={anchor} variant="ghost" compact vanish={false} aria-disabled="true" data-language-button="" data-testid="language-btn"
          aria-label={t('app.languageButtonSoon', { label: t('app.language'), language: name })}
          onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} onClick={() => setOpen(true)}>
          <Icon name="globe" />{code}
        </Button>
        {open ? (
          <Popover anchor={anchor.current} onClose={() => setOpen(false)} side="start" role="note" label={t('app.language')} data-language-note="">
            <Hint>{t('app.languageSoon')}</Hint>
          </Popover>
        ) : null}
      </>
    )
  }
  return (
    <>
      <Button ref={anchor} variant="ghost" compact vanish={false} aria-haspopup="menu" aria-expanded={String(open)} data-language-button="" data-testid="language-btn"
        aria-label={t('app.languageNow', { label: t('app.language'), language: name })} onClick={() => setOpen((v) => !v)}>
        <Icon name="globe" />{code}
      </Button>
      {open ? (
        <Popover anchor={anchor.current} onClose={() => setOpen(false)} grow="start" label={t('app.language')} data-language-menu="">
          <Menu label={t('app.language')}>
            {languages.map((l) => <MenuItem key={l.code} pressed={l.code === current} onClick={() => change(l.code)} data-row={l.code}><span lang={l.code} dir={l.dir}>{l.native}</span></MenuItem>)}
          </Menu>
        </Popover>
      ) : null}
    </>
  )
}

/** The kit stage (graphite ground and moving waves) shared by every kit screen, kept while moving between them. */
export function KitStage() {
  return (
    <>
      <StageBackground />
      <Outlet />
    </>
  )
}

/** A labelled field: the kit's small label above, the kit field below (screen readers hear the same words). */
export function Labelled({ label, children }) {
  return (
    <div>
      <Label>{label}</Label>
      {children}
    </div>
  )
}

// The refusal display parts live in their own module (refusal.jsx); the shell's screens reach them here too.
export { Problems, Refusal, RefusalText, toastRefusal } from './refusal.jsx'

/** While the app reads the stored session or loads a screen. Right after a log-in (the entrance is armed)
 *  the screen stays the bare background, so nothing flashes between the log-in's fold and the entrance. */
export function Loading({ retrying = false } = {}) {
  const { t } = useTranslation()
  if (!retrying && entranceArmed()) {
    return (
      <Page screen>
        <div role="status" aria-live="polite" className="k-sr-only">{t('app.loading')}</div>
      </Page>
    )
  }
  return (
    <Page screen>
      <div role="status" aria-live="polite">
        {!retrying && <Label>{t('app.name')}</Label>}
        <Hint>{t(retrying ? 'app.serviceRetrying' : 'app.loading')}</Hint>
      </div>
    </Page>
  )
}

/** true while the browser says it is online. */
export function useOnline() {
  const [online, setOnline] = useState(() => (typeof navigator === 'undefined' ? true : navigator.onLine !== false))
  useEffect(() => {
    const on = () => setOnline(true), off = () => setOnline(false)
    addEventListener('online', on); addEventListener('offline', off)
    return () => { removeEventListener('online', on); removeEventListener('offline', off) }
  }, [])
  return online
}

/** Focus the first field marked invalid after a failed submit. */
export function useFocusFirstInvalid(formRef, trigger) {
  const first = useRef(true)
  useEffect(() => {
    if (first.current) { first.current = false; return }
    const el = formRef.current && formRef.current.querySelector('[aria-invalid="true"]')
    if (el) el.focus()
  }, [trigger]) // eslint-disable-line react-hooks/exhaustive-deps
}

export const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
