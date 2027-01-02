// Small shell pieces, built only from kit parts (no class names, no styles).
import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Outlet } from 'react-router-dom'
import { Page, Label, Hint, Button, Choice, FormRow, StageBackground, Icon, Popover } from '@kalmex/ui/react'
import { entranceArmed } from '../../hud/entrance/entrance.js'

/** Which language Kalmex speaks, as a form row. It is English, so the control only shows it: the globe and the name in the
 *  kit's disabled look (aria-disabled: it never opens but stays focusable). `soon`: a note under it, which the control
 *  names for screen readers, says that more languages are coming. */
export function LanguageChoice({ label, soon = false, ...rest }) {
  const { t } = useTranslation()
  const noteId = useId()
  const language = t('language.name')
  return (
    <FormRow label={label} note={soon ? t('app.languageSoon') : null} noteId={noteId} data-language-soon={soon ? '' : undefined} {...rest}>
      <Choice label={t('app.languageNow', { label, language })} value="en" options={[{ value: 'en', label: language }]} icon="globe"
        aria-disabled="true" aria-describedby={soon ? noteId : undefined} data-language-switch="" />
    </FormRow>
  )
}

/** The language of the app, on the sign-in screens and the phone. */
export function LanguageSwitch() {
  const { t } = useTranslation()
  return <LanguageChoice label={t('app.language')} soon data-language-choice="" />
}

/** The same as a compact corner button (the computer's main screen, next to Log out): the globe and the language's code, in
 *  the kit's disabled look. Focused or pressed it shows the note on its own row, before it (in the empty top bar, never
 *  over a window; visible text, not a hover tooltip; Escape or a click outside closes it). */
export function LanguageButton() {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const anchor = useRef(null)
  return (
    <>
      <Button ref={anchor} variant="ghost" compact aria-disabled="true" data-language-button="" data-testid="language-btn"
        aria-label={t('app.languageButtonSoon', { label: t('app.language'), language: t('language.name') })}
        onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} onClick={() => setOpen(true)}>
        <Icon name="globe" />{t('language.code')}
      </Button>
      {open ? (
        <Popover anchor={anchor.current} onClose={() => setOpen(false)} side="start" role="note" label={t('app.language')} data-language-note="">
          <Hint>{t('app.languageSoon')}</Hint>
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
export { Problems, Refusal, RefusalText } from './refusal.jsx'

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
