// Background work and usage of the open business (backend/routers/background.py
// and backend/routers/usage.py) through the shell's backend client: the signed-in person's token and the open
// business on every request, the same client every other window uses. No token of its own.
//   createOperationsClient({ backend })
//   client.schedules()                -> { schedules }
//   client.usage()                    -> { spent_usd, reserved_usd, cap_usd, by_feature, cost_currency }
//   client.charges({ offset })        -> { charges, next_offset }
//   client.saveCap(amount)            -> { usage }                    owners and admins
// The work itself (GET /background/jobs) is the registry's one read of work: hud/work/workClient.js.
// A failed call throws Error { status, code }: the screens say it in the person's language from the status,
// never with the server's words.

const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
const query = (params) => {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params || {})) if (v !== undefined && v !== null && v !== '') q.set(k, String(v))
  const s = q.toString()
  return s ? `?${s}` : ''
}

export function createOperationsClient({ backend }) {
  async function call(path, init) {
    const response = await backend.request(path, init)
    let data = null
    try { data = await response.json() } catch { data = null }
    if (!response.ok) throw Object.assign(new Error('request failed'), { status: response.status, code: (data && (data.code || data.detail)) || '' })
    return data
  }
  return {
    schedules: () => call('/background/schedules'),
    usage: (period) => call(period ? '/usage/period' + query(period) : '/usage'),
    allUsage: (period) => call('/usage/all' + query(period), { workspace: false }),
    charges: ({ offset = 0, period } = {}) => call(`/usage/ledger${query({ offset, limit: 20, ...period })}`),
    saveCap: (amount) => call('/usage/cap', send('PUT', { monthly_cap_usd: Number(amount) })),
  }
}

// What caused a charge, by the name the meter keeps (services/usage/tags.py): "conversation", "web_search", "picture",
// "request:<METHOD> <path>" for a person's request, "platform[:label]" ... Each becomes one of a few
// words (ws.use.feature.<key>); anything else is "other".
const FEATURE_WORDS = [[/conversation|chat|brain/, 'chat'], [/search/, 'research'], [/read_image/, 'vision'], [/picture/, 'images']]
export function featureKey(feature) {
  const name = String(feature || '').toLowerCase()
  if (name.startsWith('platform')) return 'platform'
  for (const [words, key] of FEATURE_WORDS) if (words.test(name)) return key
  return name.startsWith('request:') ? 'request' : 'other'
}

/** The meter's rows by feature, added up per name the reader sees (two meter keys can both be "Chat"), most
 *  costly first: [{ key, calls, cost_usd }]. */
export function featureTotals(rows) {
  const sums = new Map()
  for (const f of rows || []) {
    const key = featureKey(f.feature)
    const s = sums.get(key) || { key, calls: 0, cost_usd: 0 }
    s.calls += Number(f.calls) || 0
    s.cost_usd += Number(f.cost_usd) || 0
    sums.set(key, s)
  }
  return [...sums.values()].sort((a, b) => b.cost_usd - a.cost_usd)
}

// The words of a failed call (no permission, or could not load or save) are chosen by the shared selection
// (shell/backend/refusal.js), with the window's own line for a 403.

// the monthly caps offered (in the provider's billing currency); the current cap is always among them
export const CAPS = [5, 10, 25, 50, 100, 150, 250, 500, 1000, 2500, 5000, 10000]
export function capChoices(current) {
  const n = Number(current)
  return Number.isFinite(n) && n > 0 && !CAPS.includes(n) ? [...CAPS, n].sort((a, b) => a - b) : CAPS
}
