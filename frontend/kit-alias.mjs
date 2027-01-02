// "@kalmex/ui" is always THIS checkout's kit, whatever node_modules/@kalmex/ui links to (vite.config.js uses these). Part
// of the page imports the kit's files by path (src/lib/kit.js), part by package name: two copies of the kit would be two
// KalmexProviders, and a part under one would not find the other's.
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const KIT = resolve(fileURLToPath(new URL('.', import.meta.url)), '../packages/kalmex-ui').split('\\').join('/')

export const kitAliases = [
  { find: /^@kalmex\/ui$/, replacement: KIT + '/src/js/index.js' },
  { find: /^@kalmex\/ui\/react$/, replacement: KIT + '/src/react/index.js' },
  { find: /^@kalmex\/ui\/(tokens|kit)\.css$/, replacement: KIT + '/src/$1.css' },
]
