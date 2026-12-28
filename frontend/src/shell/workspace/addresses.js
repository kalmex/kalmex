// The business's postal address in the web app (Settings > Business profile): the fields, which ones a
// country uses and in what order, and what they are called there. The same table lives in the backend
// (backend/services/addresses.py, which stores and checks it); backend/tests/test_addresses.py keeps the two equal.
//
//   addressRows(country)   the field keys in the order that country writes them (street first, country last)
//   regionWord(country)    'state' | 'province' | 'region' | null (the country uses none)
//   postalWord(country)    'zip' (the United States) | 'postal'
//   cleanAddress(draft)    trimmed values, only the fixed keys, empty ones left out
//   addressProblems(a)     the keys that still need a value: city and country, once anything is filled in

// FORMATS-START
export const TABLE = {"fields": {"street": 200, "unit": 100, "city": 120, "region": 120, "postal_code": 20, "country": 2}, "default": {"region": null, "postal_first": false, "postal": "postal"}, "formats": {"US": {"region": "state", "postal_first": false, "postal": "zip"}, "CA": {"region": "province", "postal_first": false, "postal": "postal"}, "BR": {"region": "state", "postal_first": false, "postal": "postal"}, "IN": {"region": "state", "postal_first": false, "postal": "postal"}, "MX": {"region": "state", "postal_first": true, "postal": "postal"}, "AU": {"region": "state", "postal_first": false, "postal": "postal"}, "IL": {"region": null, "postal_first": true, "postal": "postal"}, "DE": {"region": null, "postal_first": true, "postal": "postal"}, "FR": {"region": null, "postal_first": true, "postal": "postal"}, "ES": {"region": null, "postal_first": true, "postal": "postal"}, "IT": {"region": null, "postal_first": true, "postal": "postal"}, "NL": {"region": null, "postal_first": true, "postal": "postal"}, "BE": {"region": null, "postal_first": true, "postal": "postal"}, "AT": {"region": null, "postal_first": true, "postal": "postal"}, "CH": {"region": null, "postal_first": true, "postal": "postal"}, "SE": {"region": null, "postal_first": true, "postal": "postal"}, "NO": {"region": null, "postal_first": true, "postal": "postal"}, "DK": {"region": null, "postal_first": true, "postal": "postal"}, "FI": {"region": null, "postal_first": true, "postal": "postal"}, "PL": {"region": null, "postal_first": true, "postal": "postal"}, "PT": {"region": null, "postal_first": true, "postal": "postal"}, "CZ": {"region": null, "postal_first": true, "postal": "postal"}, "GB": {"region": null, "postal_first": false, "postal": "postal"}, "IE": {"region": null, "postal_first": false, "postal": "postal"}, "NZ": {"region": null, "postal_first": false, "postal": "postal"}, "SG": {"region": null, "postal_first": false, "postal": "postal"}, "ZA": {"region": null, "postal_first": false, "postal": "postal"}, "AE": {"region": null, "postal_first": false, "postal": "postal"}}};
// FORMATS-END

export const ADDRESS_FIELDS = Object.freeze(Object.keys(TABLE.fields))

export function formatOf(country) {
  return TABLE.formats[String(country || '').toUpperCase()] || TABLE.default
}

export function regionWord(country) { return formatOf(country).region }
export function postalWord(country) { return formatOf(country).postal }

/** The field keys in the country's own order: street, unit, then city and postal code the way that country
 *  writes them, the region where it uses one, the country last. */
export function addressRows(country) {
  const f = formatOf(country)
  const place = f.postal_first ? ['postal_code', 'city'] : ['city', 'postal_code']
  return ['street', 'unit', ...place, ...(f.region ? ['region'] : []), 'country']
}

export function cleanAddress(draft) {
  const out = {}
  for (const k of ADDRESS_FIELDS) {
    const v = String((draft && draft[k]) || '').replace(/\s+/g, ' ').trim()
    if (v) out[k] = k === 'country' ? v.toUpperCase() : v
  }
  if (out.region && !regionWord(out.country)) delete out.region
  return out
}

export function addressProblems(address) {
  const a = cleanAddress(address)
  if (!Object.keys(a).length) return []
  return ['city', 'country'].filter((k) => !a[k])
}
