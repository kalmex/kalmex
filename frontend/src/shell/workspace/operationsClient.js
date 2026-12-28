// Background work and usage of the open business (features 1.4 and 2.3, S11's routes backend/routers/background.py
// and backend/routers/usage.py) through the shell's backend client: the signed-in person's token and the open
// business on every request, the same client every other window uses. No token of its own.
//
//   createOperationsClient({ backend })
//   client.schedules()                -> { schedules }
//   client.settings()                 -> { quiet_enabled, quiet_start, quiet_end, quiet_now, quiet_until, default }
//   client.saveSettings(quiet)        -> the settings (owners and admins; the backend checks)
//   client.held({ offset })           -> { messages, next_offset }    messages held during quiet hours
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
    settings: () => call('/background/settings'),
    saveSettings: (quiet) => call('/background/settings', send('PUT', quiet)),
    held: ({ offset = 0 } = {}) => call(`/background/outbox${query({ offset, limit: 20 })}`),
    usage: (period) => call(period ? '/usage/period' + query(period) : '/usage'),
    allUsage: (period) => call('/usage/all' + query(period), { workspace: false }),
    charges: ({ offset = 0, period } = {}) => call(`/usage/ledger${query({ offset, limit: 20, ...period })}`),
    saveCap: (amount) => call('/usage/cap', send('PUT', { monthly_cap_usd: Number(amount) })),
  }
}

// What caused a charge (S11's meter, services/usage/tags.py): an explicit feature, a background job's kind,
// "request:<METHOD> <path>" for a person's request, "router:<job type>" for a routed call, "platform[:label]".
// Each becomes one of these keys (ws.use.feature.<key> in every language); anything else is "other".
export const FEATURES = ['chat', 'writing', 'research', 'vision', 'speech', 'analysis', 'agent_report', 'weekly_report',
  'email', 'social', 'documents', 'images', 'request', 'platform', 'other']
const FEATURE_WORDS = [
  // the agent runtime's own meter keys (backend/services/agent): a chat turn and its answer check are the chat,
  // reading a picture is vision (without these they fell under "Specialist reports", "Writing" and "Images")
  [/^agent_(turn|reply_check)$/, 'chat'], [/^agent_read_image$/, 'vision'],
  [/conversation|chat|history|brain/, 'chat'], [/voice|speech|tts|transcri|audio/, 'speech'],
  [/research|search|look/, 'research'], [/vision|image_read|screenshot|photo/, 'vision'],
  [/image|picture|draw/, 'images'], [/writ|draft|reply|post/, 'writing'], [/mail|inbox/, 'email'],
  [/social|reel|instagram|facebook|story|stories/, 'social'], [/document|report_storage|file|pdf/, 'documents'],
  [/weekly/, 'weekly_report'], [/agent|specialist|report/, 'agent_report'], [/analys|math|insight/, 'analysis'],
]
export function featureKey(feature) {
  const raw = String(feature || '').trim().toLowerCase()
  const plain = raw.replace(/^router:/, '').replace(/[\s-]+/g, '_')
  if (FEATURES.includes(plain) && plain !== 'request') return plain
  if (raw.startsWith('platform')) return 'platform'
  const words = raw.replace(/^request:\s*[a-z]+\s*/, '')
  for (const [re, key] of FEATURE_WORDS) if (re.test(words)) return key
  return raw.startsWith('request:') ? 'request' : 'other'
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

/** Every half hour of the day, for the quiet hours' From and Until (chosen from a list, never typed). */
export function halfHours() {
  const out = []
  for (let h = 0; h < 24; h++) for (const m of ['00', '30']) out.push(`${String(h).padStart(2, '0')}:${m}`)
  return out
}

// the monthly caps offered (in the provider's billing currency); the current cap is always among them
export const CAPS = [5, 10, 25, 50, 100, 150, 250, 500, 1000, 2500, 5000, 10000]
export function capChoices(current) {
  const n = Number(current)
  return Number.isFinite(n) && n > 0 && !CAPS.includes(n) ? [...CAPS, n].sort((a, b) => a - b) : CAPS
}
