// Which app is this, and may it still talk to the server? (feature 1.10, backend services/app_version.py)
//
// The app names itself as "<platform>/<version>": the web app from its build settings
// (VITE_KALMEX_APP_PLATFORM, default "web"; VITE_KALMEX_APP_VERSION, set by the deploy), a phone app
// wrapper by putting { platform: 'ios' | 'android', version: '1.4.2' } on window.KalmexApp before the
// page starts. The check is GET /app/version-check, answered before sign-in. Fails open: no answer, a
// broken answer or an app without a version never blocks anyone; only a clear "update_required" does.

export const PLATFORMS = ['ios', 'android', 'web']
export const APP_HEADER = 'X-Kalmex-App'

function env() {
  try { return import.meta.env || {} } catch { return {} }
}

// -> { platform, version } ; version '' when unknown (then no check is made).
export function currentApp(source = globalThis, buildEnv = env()) {
  const native = source && source.KalmexApp
  if (native && PLATFORMS.includes(String(native.platform || '').toLowerCase()) && native.version) {
    return { platform: String(native.platform).toLowerCase(), version: String(native.version).trim() }
  }
  const platform = String(buildEnv.VITE_KALMEX_APP_PLATFORM || 'web').toLowerCase()
  return { platform: PLATFORMS.includes(platform) ? platform : 'web', version: String(buildEnv.VITE_KALMEX_APP_VERSION || '').trim() }
}

export function appHeader(app) {
  return app && app.version ? `${app.platform}/${app.version}` : ''
}

// The server's answer -> what the app should do: 'update' (show the please-update screen) or 'go'.
export function decide(answer) {
  if (!answer || typeof answer !== 'object') return 'go'
  if (answer.status === 'update_required' || answer.error === 'app_update_required') return 'update'
  return 'go'
}

// Ask the server. fetcher(url, opts) is fetch; base is the backend's address. Never throws.
export async function checkAppVersion({ fetcher, base, app = currentApp(), lang = '', timeoutMs = 8000 }) {
  if (!app || !app.version || typeof fetcher !== 'function') return null
  const url = `${base}/app/version-check?platform=${encodeURIComponent(app.platform)}&version=${encodeURIComponent(app.version)}`
    + (lang ? `&lang=${encodeURIComponent(lang)}` : '')
  const ctrl = typeof AbortController === 'function' ? new AbortController() : null
  const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null
  try {
    const res = await fetcher(url, { headers: { [APP_HEADER]: appHeader(app), Accept: 'application/json' }, signal: ctrl?.signal })
    if (!res) return null
    if (res.status === 426 || res.ok) {
      const body = await res.json()
      return body && typeof body === 'object' ? { ...body, platform: body.platform || app.platform, version: body.version || app.version } : null
    }
    return null
  } catch {
    return null
  } finally {
    if (timer) clearTimeout(timer)
  }
}

// Independent of the API version gate. Only the web bundle and its sibling
// manifest participate, so deploying either server first is harmless.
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
