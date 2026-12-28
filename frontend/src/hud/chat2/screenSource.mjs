// The source files of the one chat screen (chat screen slice 1): the screen, its runtime hook and its row parts. The
// source rules that held the scaffold ChatColumn.jsx (no markup from model text, words only from the text files, a
// title never a parameter of t, the places that post, UI-only state) read these files now, together.
import { readFileSync, readdirSync } from 'node:fs'

const HERE = new URL('./', import.meta.url)
export const SCREEN_FILES = Object.freeze(['ChatScreen.jsx', 'useChatRuntime.js', 'RequestPanel.jsx', 'MailReader.jsx', 'Running.jsx',
  ...readdirSync(new URL('./rows/', HERE)).filter(f => f.endsWith('.jsx')).sort().map(f => `rows/${f}`)])

/** One file's source, or every screen file's source joined (each after a line naming it). */
export function screenSource(file = null) {
  const read = (f) => readFileSync(new URL(f, HERE), 'utf8')
  return file ? read(file) : SCREEN_FILES.map(f => `// ==== ${f}\n${read(f)}`).join('\n')
}
