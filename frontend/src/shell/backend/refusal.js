import keys from './refusalKeys.json' with { type: 'json' }

// The one way a refusal reaches a screen (lines and rules slice 1). A refusal is a value of its own kind, made only
// here: the site's own line for the error's code, else the code's line (from the catalogue refusalKeys.json), else
// the site's own fallback line. It never reads an error's message or a server's words.
// The display parts (shell/ui/pieces.jsx: Problems, Refusal, RefusalText, toastRefusal) draw only these values; a
// plain string or a key given to them is not drawn.
const made = new WeakSet()

function make(key, text) {
  const value = Object.freeze({ key, text: String(text) })
  made.add(value)
  return value
}

/** True only for a value this module made. */
export function isRefusal(value) {
  return typeof value === 'object' && value !== null && made.has(value)
}

/** The line key of a code in the catalogue. `source` names a family of codes ("auth", "connection") that is looked up
 *  first as "source:code", so a sign-in code and a server code with the same name keep their own lines. */
export function refusalKey(code, source) {
  if (typeof code !== 'string' || !code) return ''
  for (const name of source ? [source + ':' + code, code] : [code]) {
    if (Object.hasOwn(keys, name)) return keys[name]
  }
  return ''
}

/** A refusal chosen from a failed request or a refused step (`error` holds only `code` and `status` for this).
 *  `fallbackKey` says what did not happen and what to do; `codes` gives this site its own line for a code (every
 *  refusal of the server carries a code, so a site never chooses by HTTP status), `vars` the values of the line's
 *  placeholders. */
export function refusalOf(t, error, fallbackKey, { source, codes, vars } = {}) {
  if (isRefusal(error)) return error
  const code = error?.code
  const own = codes && typeof code === 'string' && Object.hasOwn(codes, code) ? codes[code] : ''
  const key = own || refusalKey(code, source) || fallbackKey
  return make(key, vars ? t(key, vars) : t(key))
}

/** A refusal this screen decides itself (a field that is empty or in the wrong shape). */
export function refusal(t, key, vars) {
  return make(key, vars ? t(key, vars) : t(key))
}
