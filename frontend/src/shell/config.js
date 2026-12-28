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
  /** Test languages (a longer marker language and a right-to-left one) are only offered in dev and test builds. */
  testLanguages: !env.PROD || env.VITE_TEST_LANGS === '1',
  /** Test-only reply timing diagnostics. On in dev and test builds and where the build sets
   *  VITE_KALMEX_TEST_TOOLS=1 (the staging build); off in the launch build, which leaves the variable unset. */
  testTools: !env.PROD || env.VITE_KALMEX_TEST_TOOLS === '1',
  /** The backend the HUD talks to. */
  backendWs: local ? `${origin.replace(/^http/, 'ws')}/api` : env.VITE_BACKEND_WS_URL || 'ws://localhost:8000/ws/chat'
})
