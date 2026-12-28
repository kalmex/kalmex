// Labels come from the destination, never from an untrusted Markdown caption.
export function cleanSourceHref(raw) {
  let href = raw.replace(/[.,!?;:]+$/, '')
  for (const [open, close] of [['(', ')'], ['[', ']']]) {
    while (href.endsWith(close) && href.split(close).length > href.split(open).length) href = href.slice(0, -1)
  }
  return href
}

/** Whether an address leads out of this app: a web address of another site. A path, a mail or phone address stays. */
export function leavesApp(href, here = globalThis.location?.origin) {
  try {
    const url = new URL(href, here || undefined)
    return ['http:', 'https:'].includes(url.protocol) && url.origin !== here
  } catch { return false }
}

export function sourceName(href) {
  try {
    const url = new URL(href)
    if (!['http:', 'https:'].includes(url.protocol)) return ''
    const host = url.hostname.replace(/^www\./, '')
    // a source that is known by its own name (Open-Meteo): the name of its domain, each part capitalised
    if (host === 'open-meteo.com' || host.endsWith('.open-meteo.com')) {
      return host.split('.').slice(-2)[0].split('-').map((part) => part.charAt(0).toUpperCase() + part.slice(1)).join('-')
    }
    return host
  } catch { return '' }
}

const letters = text => String(text || '').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')

/** What a Markdown caption says beside the site it leads to (a price, "the store"): it is shown as plain words, never as the link.
 *  Nothing for a caption that only names the site, and for one that itself looks like an address: that could name another. */
export function captionWords(caption, href) {
  const words = String(caption || '').trim(), name = sourceName(href)
  if (!name || !letters(words) || /[\p{L}\p{N}-]\.\p{L}{2,}/u.test(words)) return ''
  return letters(name).includes(letters(words)) ? '' : words
}

// Do not expose query strings, signed paths or untrusted captions in a link label.
// Repeated references to the same page keep the same name throughout the answer.
export function sourceLabels(urls) {
  const groups = new Map()
  for (const url of new Set(urls)) {
    const name = sourceName(url)
    if (!name) continue
    if (!groups.has(name)) groups.set(name, [])
    groups.get(name).push(url)
  }
  const labels = new Map()
  for (const [name, pages] of groups) {
    pages.forEach((url, i) => labels.set(url, pages.length > 1 ? `${name} (${i + 1})` : name))
  }
  return labels
}
