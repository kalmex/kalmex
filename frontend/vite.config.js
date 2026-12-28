import { defineConfig, searchForWorkspaceRoot } from 'vite'
import react from '@vitejs/plugin-react'
import { resolve } from 'path'
import { KIT, kitAliases } from './kit-alias.mjs'
import { licenseFiles } from './license-files.mjs'
import { webVersion } from './web-version.mjs'

export default defineConfig({
  plugins: [react(), licenseFiles(), webVersion()],
  // The interface kit lives beside the app (packages/kalmex-ui) and is imported from source: one React
  // for both, and the dev server may read the kit's files. "@kalmex/ui" is always this checkout's kit.
  resolve: { dedupe: ['react', 'react-dom'], alias: kitAliases },
  server: {
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), KIT] },
  },
  build: {
    rollupOptions: {
      input: { main: resolve(process.cwd(), 'index.html') },
    },
  },
  worker: { format: 'es' },
})
