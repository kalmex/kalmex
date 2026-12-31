// End-to-end tests of the app shell, sign-in and the HUD in real browsers: Chrome, Firefox, WebKit
// (Safari's engine) and WebKit at phone width. Run with: npm run test:e2e   (scripts/e2e.mjs sets the
// browser folder and starts the run). The app runs as a production build (vite preview) against the
// local sign-in stand-in (which also stands in for the backend's account and business API), so nothing
// outside this computer is needed.
import { defineConfig, devices } from '@playwright/test'
import { SELF_HOST } from './playwright.selfhost.config.mjs'

const APP_PORT = Number(process.env.E2E_APP_PORT || 5180)
const AUTH_PORT = Number(process.env.E2E_AUTH_PORT || 54400)
export const APP = `http://localhost:${APP_PORT}`
export const AUTH = `http://127.0.0.1:${AUTH_PORT}`

const desktop = { viewport: { width: 1440, height: 900 } }

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.e2e.mjs',
  testIgnore: SELF_HOST,
  outputDir: './test-results/e2e',
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list'], ['json', { outputFile: './test-results/e2e/report.json' }]],
  use: { baseURL: APP, trace: 'retain-on-failure', screenshot: 'only-on-failure', locale: 'en-US', timezoneId: 'Europe/Berlin' },
  projects: [
    { name: 'chrome', use: { ...devices['Desktop Chrome'], channel: 'chrome', ...desktop } },
    { name: 'firefox', use: { ...devices['Desktop Firefox'], ...desktop } },
    // Playwright's WebKit on Windows draws WebGL in software, and recording a trace on top of it can
    // freeze the page: its runs record a trace only on a retry
    { name: 'webkit', retries: 1, use: { ...devices['Desktop Safari'], ...desktop, trace: 'on-first-retry' } },
    { name: 'phone-webkit', retries: 1, use: { ...devices['iPhone 13'], trace: 'on-first-retry' } }
  ],
  webServer: [
    {
      command: 'node scripts/local-auth.mjs',
      url: `${AUTH}/__dev/health`,
      env: { LOCAL_AUTH_PORT: String(AUTH_PORT), LOCAL_AUTH_SITE_URL: APP },
      reuseExistingServer: false,
      timeout: 30_000
    },
    {
      command: `npx vite build --logLevel error && npx vite preview --port ${APP_PORT} --strictPort`,
      url: APP,
      env: { VITE_SUPABASE_URL: AUTH, VITE_SUPABASE_ANON_KEY: 'local-dev-anon-key', VITE_TEST_LANGS: '1', VITE_BACKEND_WS_URL: `ws://127.0.0.1:${AUTH_PORT}/ws/chat` },
      reuseExistingServer: !!process.env.E2E_REUSE,
      timeout: 300_000
    }
  ]
})
