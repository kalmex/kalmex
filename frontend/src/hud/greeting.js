import { browserZone } from '../lib/zone.js'

export function greeting(t, now, name) {
  // the browser's own zone; one it cannot use ("Etc/Unknown") is left out and Intl takes its default
  const timeZone = browserZone() || undefined
  const hour = Number(new Intl.DateTimeFormat('en', { hour: 'numeric', hourCycle: 'h23', timeZone }).format(now))
  const key = hour >= 5 && hour < 12 ? 'morning' : hour >= 12 && hour < 18 ? 'afternoon' : 'evening'
  const words = t(`hud.greeting.${key}`)
  return name?.trim() ? t('hud.greeting.withName', { greeting: words, name: name.trim() }) : words
}
