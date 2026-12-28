import { useEffect, useRef, useState } from 'react'
import { Button, Dialog, QuietButton, WindowFoot } from '@kalmex/ui/react'
import { useTranslation } from 'react-i18next'
import { usePlaceId, usePlaces } from '../../places/Places.jsx'

// Keep the form mounted. Only a successful write or explicit discard resumes navigation. `typed`: { draft, words } of
// useKeptDraft, for a form whose words outlive the screen being built again; thrown away here, they are forgotten there.
export function useFormExit(dirty, busy, save, onClose, onBack, typed) {
  const { t } = useTranslation()
  const { guard } = usePlaces()
  const place = usePlaceId()
  const thrown = useRef(null)
  useEffect(() => {
    if (!typed?.words) return
    if (!dirty) { thrown.current = null; typed.draft.keep(null) }
    else if (JSON.stringify(typed.words) !== thrown.current) { thrown.current = null; typed.draft.keep(typed.words) }
  })
  const [pending, setPending] = useState(null)
  const bypass = useRef(false)
  const latest = useRef()
  const leave = action => () => {
    if (busy || !action) return
    if (dirty) setPending(() => action)
    else action()
  }
  latest.current = { leave, out: (away) => leave(onBack || onClose || away)(), close: leave(onClose), busy }
  useEffect(() => {
    if (!dirty) return
    bypass.current = false
    const unload = event => {
      if (!bypass.current) { event.preventDefault(); event.returnValue = true }
    }
    const link = event => {
      if (bypass.current || event.defaultPrevented) return
      const outside = event.target.closest?.('[data-hud] button, [data-testid=business-switcher]')
      if (outside && !outside.closest('[data-k-id], [data-k-pop], .k-dialog, .k-pop')) {
        event.preventDefault()
        event.stopPropagation()
        latest.current.leave(() => outside.click())()
        return
      }
      const anchor = event.target.closest?.('a[href]')
      if (!anchor || anchor.target || anchor.hash || event.defaultPrevented || event.ctrlKey || event.metaKey) return
      event.preventDefault()
      event.stopPropagation()
      if (!latest.current.busy) setPending(() => () => location.assign(anchor.href))
    }
    const escape = event => {
      if (event.key !== 'Escape' || event.defaultPrevented || document.querySelector('[data-k-pop], .k-dialog')) return
      event.preventDefault()
      event.stopImmediatePropagation()
      latest.current.close()
    }
    window.addEventListener('keydown', escape, true)
    const stay = guard(place, (away) => latest.current.out(away))
    window.addEventListener('beforeunload', unload)
    document.addEventListener('click', link, true)
    return () => {
      window.removeEventListener('keydown', escape, true)
      window.removeEventListener('beforeunload', unload)
      document.removeEventListener('click', link, true)
      stay()
    }
  }, [dirty, guard, place])
  const cancel = () => setPending(null)
  async function finish(store) {
    cancel()
    if (store && !await save()) return
    if (!store && typed) { thrown.current = JSON.stringify(typed.words); typed.draft.keep(null) }
    bypass.current = true
    pending()
    queueMicrotask(() => { bypass.current = false })
  }
  const prompt = pending && <Dialog id="unsaved" title={t('form.unsaved')} onClose={cancel}>
    {/* the X goes back to the form, and an Enter that comes too early lands on it */}
    <WindowFoot away={<QuietButton icon="trash" onClick={() => finish(false)}>{t('form.throw')}</QuietButton>}>
      <Button variant="main" onClick={() => finish(true)}>{t('businessProfile.save')}</Button>
    </WindowFoot>
  </Dialog>
  return { close: leave(onClose), back: onBack && leave(onBack), leave, prompt,
    protect: () => { bypass.current = false }, allowReload: () => { bypass.current = true } }
}
