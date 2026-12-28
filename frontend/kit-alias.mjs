// "@kalmex/ui" is always THIS checkout's kit, whatever node_modules/@kalmex/ui links to (vite.config.js uses
// these). The HUD imports the kit's files by path (src/lib/kit.js), the shell by package name; when the link
// pointed at another checkout's kit, the two were different modules, the HUD's windows read no
// KalmexProvider and said the kit's English words ("Close") on a Hebrew screen (journey P, he chats).
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const KIT = resolve(fileURLToPath(new URL('.', import.meta.url)), '../packages/kalmex-ui').split('\\').join('/')

export const kitAliases = [
  { find: /^@kalmex\/ui$/, replacement: KIT + '/src/js/index.js' },
  { find: /^@kalmex\/ui\/react$/, replacement: KIT + '/src/react/index.js' },
  { find: /^@kalmex\/ui\/(tokens|kit)\.css$/, replacement: KIT + '/src/$1.css' },
]
