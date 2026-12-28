// The words that stand for a customer's name in a text, and the text once one is chosen (ClientName.jsx draws the choice).
export const SPOT = /\[\s*(?:(?:the\s+)?(?:client|customer|recipient)(?:['\u2019]?s)?(?:\s+(?:full\s+|first\s+)?name)?|(?:full\s+|first\s+)?name(?:\s+of\s+(?:the\s+)?(?:client|customer|recipient))?|\u05e9\u05dd\s+\u05d4?\u05dc\u05e7\u05d5\u05d7\u05d4?|\u05d4?\u05dc\u05e7\u05d5\u05d7\u05d4?)\s*\](?!\()/giu

export const isAddress = (text) => /^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;.]{2,}$/.test(String(text || '').trim())
export const hasSpot = (text) => String(text || '').search(SPOT) >= 0

// Every other open place of a letter: "[due date]", "[amount]". The server reads the same ones (backend/services/mind/open_places.py).
export const BRACKETS = /\[[ \t]*([^\[\]\n]{2,80}?)[ \t]*\](?!\()/gu
export const isPlace = (raw) => !hasSpot(raw) && (raw.match(/\p{L}/gu) || []).length > 1 && !/@|:\/\//.test(raw)
export const placeName = (raw) => raw.slice(1, -1).trim().toLowerCase().split(/\s+/).join(' ')

/** A text cut at what it leaves open: [{ raw, name?, place?, nth?, key? }]. The same words are the same place, but twice in one line
 *  they are two ("from [date] to [date]"). */
function pieces(text) {
  const out = [], seen = {}
  let at = 0
  for (const m of text.matchAll(BRACKETS)) {
    const name = hasSpot(m[0])
    if (!name && !isPlace(m[0])) continue
    out.push({ raw: text.slice(at, m.index) })
    at = m.index + m[0].length
    if (name) { out.push({ raw: m[0], name }); continue }
    const place = placeName(m[0]), line = text.lastIndexOf('\n', m.index) + ':' + place
    const nth = seen[line] = (seen[line] || 0) + 1
    out.push({ raw: m[0], place, nth, key: nth > 1 ? place + '\n' + nth : place })
  }
  out.push({ raw: text.slice(at) })
  return out
}

/** What stands on the screen for each piece. A sign that is there already does not stand twice ("$[amount]" with $400, "[discount]%"
 *  with 20%), nor does the word after it ("[number of days] days" with 14 days); a place that is left out takes its space along. */
function drawn(text, client) {
  const all = pieces(text)
  const given = p => client?.places?.[client.loose ? p.place : p.key]
  const out = all.map(p => ({ ...p, shown: (p.name ? client?.name : p.place ? given(p) : null) ?? p.raw }))
  out.forEach((p, i) => {
    if (!p.place || given(p) === undefined) return
    const before = out[i - 1], after = out[i + 1], next = /^\s*(\p{L}+)/u.exec(after.shown)?.[1], own = /\s(\p{L}+)$/u.exec(p.shown)
    if (/^\p{Sc}/u.test(p.shown) && before.shown.endsWith(p.shown[0])) p.shown = p.shown.slice(1)
    if (/[%\p{Sc}]$/u.test(p.shown) && after.shown.startsWith(p.shown.at(-1))) p.shown = p.shown.slice(0, -1)
    else if (own && next?.toLowerCase() === own[1].toLowerCase()) p.shown = p.shown.slice(0, own.index)
    if (p.shown === '' && /(^|\s)$/.test(before.shown) && after.shown.startsWith(' ')) after.shown = after.shown.slice(1)
    else if (p.shown === '' && / $/.test(before.shown) && /^([.,;:!?)]|\s*$|\s*\n)/.test(after.shown)) before.shown = before.shown.slice(0, -1)
  })
  return out
}

/** A text with the chosen name and with what was put into its places. */
export const filled = (text, client) => client?.name || client?.places ? drawn(String(text || ''), client).map(p => p.shown).join('') : String(text || '')

/** The places of a mail, in its order and each once: [{ key, place, nth, raw }]. The subject of an answer is the other's own. */
export function placesOf(subject, text) {
  const found = [...(/^\s*re\s*:/i.test(subject || '') ? [] : pieces(String(subject || ''))), ...pieces(String(text || ''))].filter(p => p.place)
  return found.filter((p, i) => found.findIndex(other => other.key === p.key) === i)
}

/** The text with its places after the person changed what stands on the screen into `next`: what they did not touch stays a place that can be
 *  filled anew, what they wrote over is their own words. */
export function edited(text, client, next) {
  const all = drawn(text, client), old = all.map(p => p.shown).join('')
  let a = 0, b = 0
  while (a < old.length && a < next.length && old[a] === next[a]) a++
  while (b < old.length - a && b < next.length - a && old[old.length - 1 - b] === next[next.length - 1 - b]) b++
  const end = old.length - b, put = next.slice(a, next.length - b)
  let at = 0, out = '', done = false
  for (const p of all) {
    const from = at, to = at += p.shown.length
    if (to <= a) { out += p.raw; continue }
    if (!done) { out += p.shown.slice(0, Math.max(0, a - from)) + put; done = true }
    out += from >= end ? p.raw : p.shown.slice(end - from)
  }
  if (!done) out += put
  return filled(out, client) === next ? out : next
}

const ROWS = 40
/** Everybody who can be chosen: the customers, then the people of the mailbox who are none of them. An address is looked for only among
 *  those who have one; the note is what tells two of the same name apart. */
export function known(customers, people, said, kind) {
  const words = String(said || '').toLowerCase().split(/\s+/).filter(Boolean)
  const fits = p => words.every(w => `${p.name} ${p.email} ${p.company || ''}`.toLowerCase().includes(w))
  const ours = (customers || []).map(c => ({ key: 'c' + c.id, customer: true, name: c.name || '', email: c.email || '', company: c.company || '' }))
  const taken = new Set(ours.map(c => c.email.toLowerCase()).filter(Boolean))
  const others = (people || []).filter(p => p.email && !taken.has(p.email.toLowerCase())).map(p => ({ key: 'm' + p.email, customer: false, name: p.name || '', email: p.email, company: '' }))
  return [...ours, ...others].filter(p => fits(p) && (kind === 'email' ? p.email : p.name)).slice(0, ROWS)
    .map(p => ({ ...p, note: kind === 'email' ? (p.name ? p.email : '') : p.company || p.email }))
}

/** Who a draft for nobody is most likely for: the one its words or the request name, else the first of the list; never a mailbox of their `own`.
 *  With an address already there: who that is. `unsure`: the address there is one nobody gave (an AI makes one up), so only somebody the words name takes its place. */
export function suggested(customers, people, { to = '', own = [], words = '', unsure = false }) {
  const boxes = own.map(box => String(box).toLowerCase())
  const all = known(customers, people, '', 'email').filter(p => !boxes.includes(p.email.toLowerCase()))
  if (to && !unsure) return known(customers, people, '', 'email').find(p => p.name && p.email.toLowerCase() === to.toLowerCase())
  const said = new Set(String(words).toLowerCase().match(/[\p{L}\p{M}]{3,}/gu))
  return all.find(p => p.name.toLowerCase().split(/\s+/).some(part => part.length > 2 && said.has(part))) || (unsure ? undefined : all[0])
}

/** What is chosen after one more choice. Somebody from the list brings the name and the address; what the person typed stays theirs. */
export function picked(before, one, kind, typed = false) {
  const own = before?.own || {}
  // the name that came along with an address is not the name of the next one
  if (typed) return { ...before, name: kind === 'email' && before?.by === 'email' && !own.name ? '' : before?.name || '', email: before?.email || '', [kind]: one[kind], own: { ...own, [kind]: true } }
  const other = kind === 'email' ? 'name' : 'email'
  return { ...before, by: kind, [kind]: one[kind], [other]: own[other] ? before[other] : one[other] || '', own: { ...own, [kind]: false } }
}

const SUBJECT = /^[\s*_#>]*(?:subject|\u05e0\u05d5\u05e9\u05d0)\s*[*_]*\s*:\s*[*_]*\s*(.+?)[\s*_]*$/imu

/** Whether a text of an answer is a letter somebody gets: only there are brackets places to fill. */
export const isLetter = (text) => SUBJECT.test(String(text || '')) || hasSpot(text)

/** What is made of a text for one customer: `title` stands on the paper, `name` is the file's. A letter's own subject is a
 *  better title than the question that asked for it (`letter`: not for a saved document, which has its own). */
export function clientDoc(doc, client, letter = true) {
  const title = filled((letter && SUBJECT.exec(String(doc.text || ''))?.[1]) || doc.title, client)
  return { ...doc, title, text: filled(doc.text, client), name: client?.name && !title.includes(client.name) ? `${title} - ${client.name}` : title }
}
