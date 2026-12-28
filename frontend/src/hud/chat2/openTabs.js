// What this page of Kalmex opens for the person: a website in a new tab, or one of its own pages and windows. Two ways, and each
// message opens at most once, in the page that sent it:
//   - a message that is only "open youtube" or "open settings" opens in the key press or click that sends it (`aloneOf`), so no
//     browser holds the tab back and no AI is waited for. The server gives the pattern of such a message, the address of each site
//     for this person and the list of Kalmex's own pages (GET /brain/v2/sites, services/mind/accounts.py and places.py), decides
//     the same once more when the message arrives, and says "is open" only of a tab this page says it opened;
//   - what the AI opens comes on the stream as soon as its tool has the address (`openOnce`).
// What this page sent and tried is kept for the life of the page alone: after a reload, or in a second window, the same answer
// opens nothing, and its button stands there.
import { useCallback, useEffect, useRef } from 'react'
import { useLive } from '../../live/useLive.js'
import { getWorkspaceId } from '../../lib/workspace.js'

const sent = new Set()            // the messages this very page sent
const tried = new Map()           // message -> whether the browser let its tab open

export const sentHere = (id) => { sent.add(id) }
/** true: opened; false: the browser held the tab back; undefined: nothing of this message was opened by this page. */
export const openedBy = (id) => tried.get(id)

/** A new tab at this address: false when the browser holds it back. The page it shows gets no hold on this one. */
export function openTab(address) {
  const tab = window.open('', '_blank')
  if (!tab) return false
  tab.opener = null
  tab.location.replace(address)
  return true
}

/** The tab a press opened belongs to the message it sent. */
export const openedFor = (id, tab) => { sentHere(id); tried.set(id, tab) }

/** Runs `open` for a message this page sent, once; `open` says false when the browser held it back. */
export function openOnce(id, open) {
  if (!sent.has(id) || tried.has(id)) return
  tried.set(id, true)
  if (open() === false) tried.set(id, false)
}

/** The same for what stands on this page itself (`what`), beside a tab the message may open. */
export function onceHere(id, what, run) {
  if (!sent.has(id) || tried.has(what)) return
  tried.set(what, true)
  run()
}

const calledAlone = (message, list) =>
  (list?.alone && message.length <= (list.longest || 200) && new RegExp(list.alone, 'i').exec(message)?.[1].toLowerCase().replace(/[ \t\r\n]+/g, ' ')) || null

/** The site of a message that is nothing but "open" and its name, or null. `list`: as the server gave it. */
export function siteOf(message, list) {
  const name = calledAlone(message, list)
  return (name && list.sites.find(site => site.names.includes(name) && site.address.startsWith('https://'))) || null
}

/** The same word but for one typing mistake, as services/mind/places.py `one_off` reads it. */
function oneOff(a, b) {
  let n = 0
  while (n < a.length && n < b.length && a[n] === b[n]) n += 1
  const [x, y] = [a.slice(n), b.slice(n)]
  return x.slice(1) === y || x === y.slice(1) || x.slice(1) === y.slice(1) ||
    (x.length > 1 && x[0] === y[1] && x[1] === y[0] && x.slice(2) === y.slice(2))
}

/** What a message that is nothing but "open" and a name opens: { place } a page or window of Kalmex, { address } a website, or
 *  null: then the AI finds out what is meant. A page of Kalmex comes first; one with a typing mistake comes after the sites. */
export function aloneOf(message, list) {
  const said = calledAlone(message, list)
  if (!said) return null
  const name = new RegExp(list.around || '^(.+)$').exec(said)?.[1]
  const pages = (name && list.pages) || []
  const page = pages.find(p => p.names.includes(name))
  if (page) return { place: page.place }
  const site = siteOf(message, list)
  if (site) return { address: site.address }
  const near = pages.filter(p => p.near.some(known => known[0] === name[0] && oneOff(name, known)))
  return near.length === 1 ? { place: near[0].place } : null
}

/** The list, read once when the chat opens and again when an account may have changed: the window of the connected accounts was
 *  closed, or, with several of them, a card was carried out. Gives the look-up of a press (`aloneOf`). The accounts are one
 *  business's, so its list serves that business alone. Without a list the AI opens what was asked for. */
export function useSites(backend, accountsOpen) {
  const list = useRef(null)
  const business = getWorkspaceId()
  const read = useCallback(() => {
    Promise.resolve().then(() => backend.json('/brain/v2/sites')).then(got => { list.current = { ...got, business } }).catch(() => {})
  }, [backend, business])
  useEffect(() => { if (!accountsOpen) read() }, [read, accountsOpen])
  useLive(['actions.done'], () => { if (list.current?.several) read() })
  return useCallback(message => aloneOf(message, list.current?.business === getWorkspaceId() ? list.current : null), [])
}
