// The agent runtime's settings through the shell's backend client (it names the person
// and the open business on every request).
//
//   createAgentClient({ backend })
//   client.settings()            -> { modes: { kind: 'off' | 'ask' | 'auto' }, paused, paused_at, kinds: [{ kind,
//                                   default, modes, outward, label }], suggestions: [{ kind, approved, suggested_mode }] }
//   client.setMode(kind, mode)   -> the settings (owners and admins; the backend and the database check it again)
//   client.pause(), resume()     -> the settings: one switch pauses everything the agent does outside Kalmex
// Errors throw Error { status, message }.

const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export const MODE_ORDER = ['off', 'ask', 'auto']

/** The chip state of a mode (kit chip states). */
export function modeChip(mode) {
  return { off: 'paused', ask: 'needs', auto: 'done' }[mode] || 'info'
}

export function createAgentClient({ backend }) {
  async function call(path, init) {
    const response = await backend.request(path, init)
    let data = null
    try { data = await response.json() } catch { data = null }
    if (!response.ok) {
      const detail = data && data.detail
      throw Object.assign(new Error(typeof detail === 'string' ? detail : `The request failed (${response.status}).`),
        { status: response.status })
    }
    return data
  }
  return {
    settings: () => call('/agent/settings'),
    setMode: (kind, mode) => call(`/agent/settings/modes/${encodeURIComponent(kind)}`, send('PUT', { mode })),
    pause: () => call('/agent/pause', { method: 'POST' }),
    resume: () => call('/agent/resume', { method: 'POST' }),
  }
}
