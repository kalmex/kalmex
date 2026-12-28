// What an answer offers to open, as a button under its words: a window or a page of Kalmex, or an address in a new tab.
// The server's note names it, never the words of the answer. What the person asked to open also opens by itself (OpenNow), once
// and only in the page that sent the message (openTabs.js), as soon as the server knows its address.
// A browser lets a page open a tab only for a few seconds after a press (Chrome: 5), and an answer can take longer; for a
// site whose pop-ups the person allowed it always does. So it is always tried, and a tab that was held back is said.
import { useEffect, useState } from 'react'
import { Button, Cluster, Data, Hint, Stack } from '@kalmex/ui/react'
import { usePlaces } from '../../../shell/places/Places.jsx'
import { openOnce, openTab, openedBy } from '../openTabs.js'

// a page of Kalmex by its address, or a window by its name: the server's list (services/mind/places.json) names no other
export const PLACE = /^(\/([a-z]+(\?[\w=&-]+)?)?|[a-z][a-z-]*(:[\w-]+)*)$/
const WEB = /^https?:\/\//
const CLOSE = /^close(:|$)/        // a window the person asked to close: done at once, and no button of it stands under the answer
const WHAT = ['mail', 'draft', 'entry', 'task', 'document', 'made']

const labelOf = (n, t) => {
  if (n.place && n.name) return t('hud.chat2.open.site', { site: n.name })
  if (n.place === 'usage') return t('hud.chat2.open.usage')
  if (n.what !== 'mail' && WHAT.includes(n.what)) return t(`hud.chat2.open.${n.what}`)
  // Old notes can carry the whole URL as their name. Use the actual destination,
  // including a nonstandard port, and leave the path and query out of the label.
  try {
    const url = new URL(n.url)
    if (url.origin === 'https://mail.google.com' && url.pathname.startsWith('/mail/') && url.hash) return t('hud.chat2.open.gmail')
    if (n.what === 'mail') return t('hud.chat2.open.mail')
    return t('hud.chat2.open.site', { site: url.host.replace(/^www\./, '') })
  } catch { return null }
}

/** A manual destination can be inspected before opening it, including on a touch screen. */
function Destination({ note, go, t }) {
  const [expanded, setExpanded] = useState(false)
  const label = labelOf(note, t)
  if (!label) return null
  const button = <Button compact variant="secondary" data-testid="chat2-open" title={note.url}
    onClick={() => (note.place ? go(note.place) : window.open(note.url, '_blank', 'noopener,noreferrer'))}>{label}</Button>
  if (note.place || note.now) return button
  return <Stack>
    <Cluster>
      {button}
      <Button variant="link" aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>
        {t('hud.chat2.open.address')}
      </Button>
    </Cluster>
    {expanded && <Hint data-wrap><Data of="business">{note.url}</Data></Hint>}
  </Stack>
}

/** Goes to a place of Kalmex; a document of the chat opens in the chat's own window for it, and home is no window over it. */
export function useGo(onOpen) {
  const { place: here, open, close, leaveTo } = usePlaces()
  // "close:settings" closes that window and those over it; "close" the one that is open; nothing open: nothing happens
  const shut = name => { if (here && (!name || here.name.split(':')[0] === name.split(':')[0])) close() }
  return place => (CLOSE.test(place) ? shut(place.slice(6)) : place.startsWith('result:') ? onOpen({ resultId: place.slice(7) }) : place === '/' ? leaveTo(place) : open(place))
}

export function OpenThis({ rid, notes, onOpen, t }) {
  const go = useGo(onOpen)
  const offers = (notes || []).filter(n => n?.key === 'open' && (n.place ? PLACE.test(n.place) && !CLOSE.test(n.place) : WEB.test(n.url)))
  if (!offers.length) return null
  return <><Cluster data-hud="card-buttons">
    {offers.map(n => <Destination key={n.place || n.url} note={n} go={go} t={t} />)}
  </Cluster>
  {openedBy(rid) === false ? <Hint data-wrap data-testid="chat2-open-held">{t('hud.chat2.open.held')}</Hint> : null}</>
}

/** The window an answer closes: its note says it too, for an answer that was there before the live line told it. */
export const closingOf = (answer) => (answer?.notes || []).find(n => n?.key === 'open' && n.now && CLOSE.test(n.place || ''))?.place

export function OpenNow({ rid, at, onOpen }) {
  const go = useGo(onOpen)
  useEffect(() => {
    openOnce(rid, () => {
      if (WEB.test(at)) return openTab(at)
      if (PLACE.test(at)) go(at)
      return true
    })
  }, [rid, at]) // eslint-disable-line react-hooks/exhaustive-deps -- once for each request
  return null
}
