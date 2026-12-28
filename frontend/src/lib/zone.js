// The browser's own time zone, only when this browser can actually use it. A browser that cannot tell its zone
// reports "Etc/Unknown", which its own Intl then refuses ("Invalid time zone specified"): every place that hands
// the browser's zone back to Intl, or suggests it to the backend, goes through here.

/** True for a zone name this browser's Intl accepts (not empty, not "Etc/Unknown"). */
export function usableZone(zone) {
  if (!zone || typeof zone !== 'string' || zone === 'Etc/Unknown') return false
  try { new Intl.DateTimeFormat('en', { timeZone: zone }); return true } catch { return false }
}

/** The browser's zone when it is usable, else '' (callers then leave the zone out and Intl uses its default). */
export function browserZone() {
  let zone = ''
  try { zone = Intl.DateTimeFormat().resolvedOptions().timeZone || '' } catch { /* old browser */ }
  return usableZone(zone) ? zone : ''
}
