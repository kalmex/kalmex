
import { waitingPath } from './waiting.js'

const post = (body) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export function createWorkClient({ backend }) {
  async function call(path, init) {
    const response = await backend.request(path, init)
    let data = null
    try { data = await response.json() } catch { data = null }
    const ok = response.ok ?? (response.status >= 200 && response.status < 300)   // a Response, or a bare status
    if (!ok) throw Object.assign(new Error('request failed'), { status: response.status, code: (data && (data.code || data.detail)) || '' })
    return data
  }
  return {
    items: () => call('/background/jobs'),
    waiting: () => call(waitingPath),
    stop: (wid, job) => call(`/brain/v2/actions/${encodeURIComponent(job)}/job`, post({ do: 'stop' }))
  }
}
