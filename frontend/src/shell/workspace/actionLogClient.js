// The Action log's one read: GET /background/actions is the registry's actions.done (backend/
// services/registry/reads.py actions_done, op `screen`), the same read the chat's look and the home screen's lines use,
// through the shell's backend client (it names the signed-in person and the open business on every request).
//
// Only the first page opened by the person records a visit. A home read, refresh or filter never does.
// A failed call throws Error { status, code }: the screens say it in the person's language, never the server's words.

export const OUTCOMES = ['done', 'waiting', 'failed', 'rejected', 'expired', 'stopped', 'not_confirmed', 'blocked', 'mixed', 'attention']

const KEYS_AT_ONCE = 100       // rows one read gives by their keys

export function createActionLogClient({ backend }) {
  async function read(path, init) {
    const response = await backend.request(path, init)
    let data = null
    try { data = await response.json() } catch { data = null }
    const ok = response.ok ?? (response.status >= 200 && response.status < 300)
    if (!ok) throw Object.assign(new Error('request failed'), { status: response.status, code: (data && (data.code || data.detail)) || '' })
    return data
  }
  return {
    /** A page of lines: one action, or several of one kind and end on one day (`fold`, `count`, `keys`). */
    async page({ outcome, limit = 30, offset = 0, visit = false } = {}) {
      const query = new URLSearchParams({ limit: String(limit), offset: String(offset) })
      if (outcome) query.set('outcome', outcome)
      return visit ? read(`/background/actions/visit?${query}`, { method: 'POST' }) : read(`/background/actions?${query}`)
    },
    /** These rows as they are now. A row the person may not read any more is not among them. */
    async rows(keys, { fold = true } = {}) {
      const pages = []
      for (let at = 0; at < keys.length; at += KEYS_AT_ONCE) {
        pages.push(await read(`/background/actions?rows=${keys.slice(at, at + KEYS_AT_ONCE).join()}&fold=${fold}`))
      }
      return { ...pages[0], rows: pages.flatMap(page => page.rows) }
    },
  }
}
