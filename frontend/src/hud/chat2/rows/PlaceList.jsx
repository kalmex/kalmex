// Every page and window of Kalmex under an answer, in groups, each a link (owner, 27 Dec: "a list with links that open each"). The
// server sends the list whole (services/mind/places.json), so no model writes it from memory and leaves half of it out.
import { Button, Data, Label } from '@kalmex/ui/react'
import { PLACE, useGo } from './OpenThis.jsx'

const GROUPS = ['day', 'work', 'business', 'kalmex', 'settings', 'system']

export function PlaceList({ notes, onOpen, t }) {
  const go = useGo(onOpen)
  const groups = (notes || []).find(n => n?.key === 'places')?.groups
  if (!Array.isArray(groups)) return null
  return (
    <div className="cb-places" data-testid="chat2-places">
      {groups.filter(g => GROUPS.includes(g?.group) && Array.isArray(g.pages)).map(g => (
        <div key={g.group} role="group" aria-label={t(`hud.chat2.places.${g.group}`)}>
          <Label>{t(`hud.chat2.places.${g.group}`)}</Label>
          {g.pages.filter(p => typeof p?.name === 'string' && PLACE.test(p.place)).map(p => (
            <Button key={p.place} variant="link" onClick={() => go(p.place)}><Data of="business">{p.name}</Data></Button>
          ))}
        </div>
      ))}
    </div>
  )
}
