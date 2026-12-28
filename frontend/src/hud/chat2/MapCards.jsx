import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { sourceLabels } from '../../../../packages/kalmex-ui/src/js/sourceLinks.js'
import { Data, DocumentLink, Hint, Stack, Text } from '../../lib/kit.js'

// Google's list and slant marks are not words: the line keeps its text and its bold name.
const plainLines = (text) => text.split('\n').map(line => line.replace(/^\s*[*-]\s+/, '').replace(/(^|[^*])\*([^*\s][^*]*)\*(?!\*)/g, '$1$2'))

// Keep provider text inert. Only the associated place citations are links.
function MapCard({ card, t }) {
  const [expired, setExpired] = useState(card.expired)
  useEffect(() => {
    if (card.expired) return
    const end = Date.now() + card.seconds * 1000
    let timer
    function check() {
      const left = end - Date.now()
      if (left <= 0) setExpired(true)
      else timer = setTimeout(check, Math.min(left, 2147483647))
    }
    check()
    return () => clearTimeout(timer)
  }, [card])
  if (expired) {
    return <Hint data-wrap>{t('hud.chat2.maps.expired')}</Hint>
  }
  const labels = sourceLabels(card.links.map(link => link.url))
  const seen = new Set()
  const repeated = new Set()
  for (const { name } of card.links) {
    if (seen.has(name)) repeated.add(name)
    seen.add(name)
  }
  return <Stack>
    <Stack as="section" data-testid="maps-card" aria-label={t('hud.chat2.source.maps_lookup')}>
      <Text><strong>{t('hud.chat2.source.maps_lookup')}</strong></Text>
      <Text><Data of="model">{plainLines(card.text).map((line, i) =>
        <span key={i}>{i > 0 && <br />}{line.split(/(\*\*[^*]+\*\*)/g).map((part, j) =>
          j % 2 ? <strong key={j}>{part.slice(2, -2)}</strong> : part)}</span>)}</Data></Text>
      {card.links.map(({ name, url }, i) => labels.has(url) ?
        <DocumentLink key={i} href={url}><Data of="business">
          {!name ? labels.get(url) : repeated.has(name) ? `${name} - ${labels.get(url)}` : name}
        </Data></DocumentLink> : null)}
    </Stack>
    {card.outside && <Hint data-wrap>{t('hud.chat2.maps.outside', { town: card.outside })}</Hint>}
    <Text>{t('hud.chat2.maps.call')}</Text>
  </Stack>
}

export function MapCards({ chat, request, load }) {
  const { t } = useTranslation()
  const [cards, setCards] = useState([])
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    setCards([])
    load(chat, request, signal).then(data => {
      if (!signal.aborted) setCards((data.sources || []).filter(row => row.maps).map(row => row.maps))
    }).catch(() => { if (!signal.aborted) setCards([]) })
    return () => controller.abort()
  }, [chat, request, load])
  return cards.map((card, i) => <MapCard key={i} card={card} t={t} />)
}
