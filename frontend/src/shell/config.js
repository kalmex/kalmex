// App settings read once at start. In development the app talks to the local sign-in stand-in
// (scripts/local-auth.mjs); a production build must be given the sign-in service address, and shows a
// clear message instead of a blank page when it is missing.

const env = import.meta.env || {}
const local = globalThis.KALMEX_SELF_HOST
const origin = globalThis.location?.origin || ''

const LOCAL_AUTH_URL = 'http://127.0.0.1:54321'
const LOCAL_AUTH_KEY = 'local-dev-anon-key'

const authUrl = local ? `${origin}/supabase` : env.VITE_SUPABASE_URL || (env.PROD ? '' : LOCAL_AUTH_URL)
const authKey = local?.anonKey || env.VITE_SUPABASE_ANON_KEY || (env.PROD ? '' : LOCAL_AUTH_KEY)

export const config = Object.freeze({
  selfHost: Boolean(local),
  authUrl,
  authKey,
  /** True when the sign-in service address and key are known. */
  authReady: Boolean(authUrl && authKey),
  /** A development or test build: the browser tests drive the orb's states in it (hud/HudScreen.jsx). */
  testBuild: !env.PROD || env.VITE_TEST_LANGS === '1',
  /** The server's web address, without a slash at its end. */
  backendUrl: local ? `${origin}/api` : (env.VITE_BACKEND_URL || 'http://localhost:8000').replace(/\/+$/, '')
})
