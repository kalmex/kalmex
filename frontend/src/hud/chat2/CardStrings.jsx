// The string from a waiting card to the message it came from, as a node editor draws its connections (owner, 27 Dec: "like N8N
// flexible strings"). It hangs between the card and the line "1 request" in the answer, bends as either of them moves, and light runs
// along it from the message to the card. While the message is out of view the string leads to the edge behind which it stands.
// Only a picture: it takes no press and a screen reader does not hear it (the card names its message already).
import { useLayoutEffect, useRef } from 'react'

const PORT = 26           // a string leaves a card at the height of its message, but never above its first line
const FOOT = 60           // nor beside its buttons
const SLACK = 34          // how far a short string still swings out
const STILL = 0.4         // px: less than this is no movement

const reduced = () => !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

/** The two ends: { from: the message's, to: the card's, away: the message is out of view }, in the window's px; null: nothing to join. */
export function endsOf(card, log) {
  const message = log.querySelector(`[data-k-exchange][data-request-id="${CSS.escape(card.dataset.message)}"]`)
  if (!message) return null
  const view = log.getBoundingClientRect(), a = card.getBoundingClientRect(), whole = message.getBoundingClientRect()
  const mark = message.querySelector('.cb-line__mark')
  const b = (mark || message).getBoundingClientRect()
  if (!a.width || !b.width) return null
  const right = whole.left >= a.left                       // the cards stand before the chat, or after it from right to left
  const y = mark ? b.top + b.height / 2 : Math.min(b.top + 40, b.bottom)
  const seen = Math.min(Math.max(y, view.top + 10), view.bottom - 10)
  const away = Math.abs(seen - y) > 1
  const x = away || !mark ? (right ? whole.left : whole.right) : right ? b.left - 5 : b.right + 5
  const port = Math.max(a.top + PORT, Math.min(seen, a.bottom - FOOT))
  return { from: { x, y: seen }, to: { x: right ? a.right : a.left, y: port }, away }
}

/** A string between two ends; `bend`: how far it hangs through at this moment. */
export function curve({ from, to }, bend = 0) {
  const side = from.x >= to.x ? 1 : -1
  const reach = Math.max(SLACK, Math.abs(from.x - to.x) * 0.55)
  const n = v => Math.round(v * 10) / 10
  return `M${n(from.x)} ${n(from.y)} C${n(from.x - side * reach)} ${n(from.y + bend)} ${n(to.x + side * reach)} ${n(to.y + bend)} ${n(to.x)} ${n(to.y)}`
}

/** `parts`: what stands in the column now, as text (RequestPanel.jsx): other cards get strings of their own. */
export function CardStrings({ parts }) {
  const drawing = useRef(null)
  useLayoutEffect(() => {
    const svg = drawing.current
    if (!svg) return undefined
    const log = document.querySelector('[data-hud="transcript"]')
    if (!log) return undefined
    const strings = [...document.querySelectorAll('.cb-block .cb-card[data-message]')].map(card => {
      const group = document.createElementNS('http://www.w3.org/2000/svg', 'g')
      group.innerHTML = '<path class="cb-string"/><path class="cb-string__light" pathLength="100"/><circle class="cb-string__end" r="3.5"/><circle class="cb-string__end" r="3.5"/>'
      svg.append(group)
      return { card, group, bend: 0, speed: 0, last: null, drawn: '' }
    })
    const still = reduced()
    let frame = 0
    const draw = () => {
      frame = requestAnimationFrame(draw)
      for (const s of strings) {
        const ends = s.card.isConnected && s.card.checkVisibility?.({ visibilityProperty: true }) !== false ? endsOf(s.card, log) : null
        s.group.toggleAttribute('data-off', !ends)
        if (!ends) continue
        // a movement of the ends pulls the string along, and it swings back: a light spring, never a loop of its own
        const gap = ends.from.y - ends.to.y
        if (!still) {
          const pull = s.last === null ? 0 : gap - s.last
          s.speed = (s.speed + pull * 0.35 - s.bend * 0.09) * 0.84
          s.bend = Math.abs(s.bend + s.speed) < STILL && Math.abs(s.speed) < STILL ? 0 : Math.max(-90, Math.min(90, s.bend + s.speed))
        }
        s.last = gap
        const d = curve(ends, s.bend), state = s.card.dataset.state + ends.away
        if (d + state === s.drawn) continue
        s.drawn = d + state
        const [line, light, start, end] = s.group.children
        line.setAttribute('d', d)
        light.setAttribute('d', d)
        for (const [dot, at] of [[start, ends.from], [end, ends.to]]) { dot.setAttribute('cx', at.x); dot.setAttribute('cy', at.y) }
        s.group.dataset.state = s.card.dataset.state
        s.group.toggleAttribute('data-away', ends.away)
      }
    }
    draw()
    return () => {
      cancelAnimationFrame(frame)
      for (const { group } of strings) group.remove()
    }
  }, [parts])
  return <svg ref={drawing} className="cb-strings" aria-hidden="true" focusable="false" data-testid="chat2-strings" />
}
