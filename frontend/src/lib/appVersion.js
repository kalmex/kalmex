// May this page still talk to the server? (backend services/app_version.py)
// The page names itself as "web/<version>", its version from the build (VITE_KALMEX_APP_VERSION). The check is
// GET /app/version-check, answered before sign-in. Fails open: no answer, a broken answer or a page without a version
// never blocks anyone; only a clear "update_required" does.

/** The version of this build; '' when it has none (then no check is made). */
export const appVersion = (env = import.meta.env || {}) => String(env.VITE_KALMEX_APP_VERSION || '').trim()

// The server's answer -> what the app should do: 'update' (show the please-update screen) or 'go'.
export function decide(answer) {
  if (!answer || typeof answer !== 'object') return 'go'
  if (answer.status === 'update_required' || answer.error === 'app_update_required') return 'update'
  return 'go'
}

// Ask the server. fetcher(url, opts) is fetch; base is the backend's address. Never throws.
export async function checkAppVersion({ fetcher, base, version, timeoutMs = 8000 }) {
  if (!version) return null
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), timeoutMs)
  try {
    const res = await fetcher(`${base}/app/version-check?platform=web&version=${encodeURIComponent(version)}`,
      { headers: { 'X-Kalmex-App': `web/${version}`, Accept: 'application/json' }, signal: ctrl.signal })
    if (res.status !== 426 && !res.ok) return null
    const body = await res.json()
    return body && typeof body === 'object' ? { ...body, version: body.version || version } : null
  } catch {
    return null
  } finally {
    clearTimeout(timer)
  }
}

// A newer page is out (hud/WebUpdate.jsx): only the page's files and version.json beside them take part, not the server.
export const webBuild = typeof __WEB_BUILD__ === 'undefined' ? '' : __WEB_BUILD__

/** The build that is out now and what is new in it: { id, news }, or null. */
export async function latestWeb(signal) {
  try {
    const response = await fetch('/version.json', { cache: 'no-store', signal })
    if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) return null
    const { id, news } = await response.json()
    if (typeof id !== 'string' || !/^[a-zA-Z0-9._-]{1,128}$/.test(id)) return null
    return { id, news: Array.isArray(news) ? news.filter(line => typeof line === 'string').slice(0, 5) : [] }
  } catch { return null }
}
