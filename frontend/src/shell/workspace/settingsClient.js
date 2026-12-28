// The open business's settings and keys, and the person's own preferences, through
// the shell's backend client (it names the person and the open business on every request).
//
//   createSettingsClient({ backend })
//   client.settings()                 -> { settings, options, role, can_change, vault }
//   client.saveSettings(changes)      -> the same view, saved (owners and admins; the backend checks)
//   client.connections()              -> { connections: [{ name, label, group, secret, set, status, value_hint, value }], can_change, vault }
//   client.saveConnections(values)    -> the connections after storing them (a key goes encrypted into the vault)
//   client.removeConnection(name)
//   client.preferences()              -> { language, sounds, layout }   (the person's own, in every business)
//   client.savePreferences(changes)
//
//   loadLocale(client)                the business's settings into lib/format.js (every business time and
//                                     amount the shell shows follows them); never throws
import { setLocaleSettings } from '../../lib/format.js'
import { browserZone, usableZone } from '../../lib/zone.js'
import { currencyOf, detectPlace } from './regions.js'

const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export function createSettingsClient({ backend }) {
  return {
    settings: () => backend.json('/workspace/settings'),
    searchRegionCities: (country, query, signal) => backend.json(
      `/workspace/settings/cities?${new URLSearchParams({ country, q: query })}`, { signal }),
    saveSettings: (changes) => backend.json('/workspace/settings', send('PUT', changes)),
    async saveRegionSettings(changes) {
      const save = () => backend.json('/workspace/settings', send('PUT', changes))
      try {
        return await save()
      } catch (error) {
        if (error.status !== 409) throw error
        return save()
      }
    },
    connections: () => backend.json('/workspace/connections'),
    saveConnections: (values) => backend.json('/workspace/connections', send('PUT', { values })),
    removeConnection: (name) => backend.json(`/workspace/connections/${encodeURIComponent(name)}`, { method: 'DELETE' }),
    preferences: () => backend.json('/me/preferences', { workspace: false }),
    savePreferences: (changes) => backend.json('/me/preferences', { ...send('PUT', changes), workspace: false })
  }
}

/** Hand a settings view (GET or PUT /workspace/settings) to the formatting helper. */
export function applySettings(view) {
  if (view && view.settings) setLocaleSettings({ ...view.settings, country_codes: view.options?.countries || [] })
  return view
}

/** Load the business's settings into the formatting helper. -> the view, or null when they could not load. */
export async function loadLocale(client) {
  try { return applySettings(await client.settings()) } catch { return null }
}

/** What a new business starts from: the browser's time zone (only one it can resolve), and the country and
 * currency the person gave at sign-up. The backend keeps the default for any value it does not know. */
export function startSettings(region, zone = browserZone()) {
  const start = {}
  if (usableZone(zone)) start.timezone = zone
  if (region && region.country) start.country = region.country
  if (region && region.currency) start.currency = region.currency
  return start
}

/** Use the current device for a business's starting location, including its country when known. */
export function detectedSettings() {
  const { country, zone } = detectPlace()
  return startSettings({ country, currency: currencyOf(country) }, zone)
}
