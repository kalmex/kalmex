import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Window, QuietButton, Text, Stack, WindowFoot } from '@kalmex/ui/react'
import { useWorkspace } from '../WorkspaceProvider.jsx'
import { usePlaces } from '../../places/Places.jsx'

// Mounted by the existing once-per-person welcome. Use the values the server accepted. `away`: the quiet way out; the one main press is
// the child.
export function WelcomeWindow({ children, away, ...props }) {
  const { settings, formats, workspace } = useWorkspace()
  const { t } = useTranslation()
  const { open } = usePlaces()
  const [region, setRegion] = useState(null)
  useEffect(() => {
    let active = true
    if (workspace.role === 'owner') settings.settings().then(({ settings: values }) => {
      if (active && values.country && values.currency && values.week_start) setRegion(values)
    }).catch(() => {})
    return () => { active = false }
  }, [settings, workspace.id, workspace.role])
  return <Window {...props}>
    {region && <Stack data-region-notice="">
      <Text>{t('form.region', { country: formats.countryName(region.country), currency: region.currency,
        day: t(`ws.settings.week.${region.week_start}`) })}</Text>
      <div><QuietButton icon="place" onClick={() => open('settings:region')}>{t('ws.settings.placeChange')}</QuietButton></div>
    </Stack>}
    <WindowFoot plain away={away}>{children}</WindowFoot>
  </Window>
}
