import { randomUUID } from 'node:crypto'
import { existsSync, readFileSync } from 'node:fs'

// Which release this is: a release package holds it in VERSION, its tag or else its commit; a checkout holds the
// unfilled pattern, which names nothing.
export function packagedVersion(file = new URL('../VERSION', import.meta.url)) {
  const text = existsSync(file) ? readFileSync(file, 'utf8') : ''
  return text.includes('$') ? '' : text.trim().split(/\s+/)[0]
}

// What is new, newest first (news.json; the chat's copy is backend/services/mind/news.json and must stay the same).
const NEWS = JSON.parse(readFileSync(new URL('./news.json', import.meta.url), 'utf8'))

// Each web build carries its own id, in the code and in version.json: an open page sees that a newer one is out, and what is new in it.
export function webVersion(id = randomUUID()) {
  return {
    name: 'web-version',
    apply: 'build',
    config: async (_, { mode }) => {
      // a setting of the deploy wins; the page and the code read this one name
      const { loadEnv } = await import('vite')
      const name = 'VITE_KALMEX_APP_VERSION'
      process.env[name] = loadEnv(mode, process.cwd(), name)[name] || packagedVersion()
      return { define: { __WEB_BUILD__: JSON.stringify(id) } }
    },
    generateBundle() {
      this.emitFile({ type: 'asset', fileName: 'version.json', source: JSON.stringify({ id, news: NEWS[0].new }) })
    },
  }
}
