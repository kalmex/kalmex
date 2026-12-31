// Browser tests of the self-hosted key setup, the AI models window, the AI line and the chat's "Add a key".
// The app is the production build (vite preview) behind scripts/selfhost-standin.mjs, one origin with the
// account stand-in and an in-memory AI state. Ports from 18700. Run: npx playwright test -c playwright.selfhost.config.mjs
import { defineConfig, devices } from '@playwright/test'

const WEB = Number(process.env.SH_WEB_PORT || 18700)
const STAND = Number(process.env.SH_STAND_PORT || 18701)
const AUTH = Number(process.env.SH_AUTH_PORT || 18702)

/** The test files of this setup; the other one (playwright.config.mjs) runs all the rest. */
export const SELF_HOST = ['**/key-setup.e2e.mjs', '**/models-window.e2e.mjs', '**/one-window.e2e.mjs', '**/key-state.e2e.mjs']

export default defineConfig({
  testDir: './e2e',
  testMatch: SELF_HOST,
  outputDir: './test-results/selfhost',
  timeout: 120_000,
  expect: { timeout: 20_000 },
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: { baseURL: `http://127.0.0.1:${STAND}`, locale: 'en-US', ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } },
  webServer: [
    { command: `npx vite build --logLevel error && npx vite preview --port ${WEB} --strictPort`, url: `http://localhost:${WEB}`,
      env: { VITE_TEST_LANGS: '1' }, reuseExistingServer: !!process.env.E2E_REUSE, timeout: 240_000 },
    { command: `node scripts/selfhost-standin.mjs --port ${STAND} --web http://localhost:${WEB} --auth-port ${AUTH}`,
      url: `http://127.0.0.1:${STAND}/__dev/state`, reuseExistingServer: !!process.env.E2E_REUSE, timeout: 30_000 },
  ],
})
