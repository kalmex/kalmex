import { useTranslation } from 'react-i18next'
import { Field, Hint, Up, Icon } from '@kalmex/ui/react'
import { Labelled } from '../ui/pieces.jsx'
import minimum from './minimum.json' with { type: 'json' }

export const longEnough = value => Array.from(value).length >= minimum
export const passwordRule = { minimum }

export function NewPassword({ label, value, invalid, onChange, hintId }) {
  const { t } = useTranslation()
  return <Labelled label={label}>
    <Field label={label} name="password" type="password" autoComplete="new-password" minLength={minimum}
      revealLabel={t('auth.showPassword')}
      value={value} onChange={onChange} aria-invalid={invalid ? 'true' : undefined} aria-describedby={hintId} />
    <Hint id={hintId} role="status">
      {longEnough(value) && !invalid
        ? <Up><Icon name="check" />{t('auth.newPassword.lengthMet')}</Up>
        : t('auth.hint.password', passwordRule)}
    </Hint>
  </Labelled>
}
