// Where the waiting cards stand beside the chat: a card reaches from the top to the bottom of its
// message, as far as that is in view and the free column allows. Of several, the newest stands at its message and each
// other one a message further up, else right over the one below it. A card that needs more room than its message grows
// upward; what those above it need is always kept free. The column begins under the Overview panel, as tall as that is
// now. More cards than it holds stand close together and scroll.
import { useLayoutEffect, useRef } from 'react'

const AIR = 12          // under the Overview panel
const GAP = 8           // between cards, and between the parts of the column (requests.css)
const LEAST = 120       // about one card: with less left under the opened Overview panel, the cards wait until it closes
const BUTTONS = 12      // over the buttons of a card, at least (requests.css)

const height = el => el?.getBoundingClientRect().height || 0

/** The height a card needs. */
function needs(card) {
  const [top, buttons] = card.children
  const edge = top.getBoundingClientRect().top - card.getBoundingClientRect().top
  return Math.ceil(2 * edge + height(top) + (buttons ? BUTTONS + height(buttons) : 0))
}

/** The ref of the column. In it `data-message` names the message a card belongs to. `parts`: what stands in the column
 *  now, as text: another part is measured afresh. */
export function useCardPlaces(parts) {
  const column = useRef(null)
  useLayoutEffect(() => {
    const el = column.current
    const log = el && document.querySelector('[data-hud="transcript"]')
    if (!log) return undefined
    const panel = log.parentElement
    const lamp = document.querySelector('[data-hud="lamp"]')
    const own = [...el.querySelectorAll('[data-message]')]
    const others = [...el.firstElementChild.children].filter(part => !part.contains(own[0]))
    const place = () => {
      // the chat reaches from the top of the window to where the column ends; measured in it, so its sliding in moves nothing
      const chat = panel.getBoundingClientRect()
      const top = lamp ? Math.ceil(lamp.getBoundingClientRect().bottom) + AIR : el.offsetTop
      if (lamp) el.style.insetBlockStart = top + 'px'
      const free = Math.floor(chat.height) - top
      el.style.visibility = free < LEAST ? 'hidden' : ''
      const room = free - others.reduce((sum, part) => sum + Math.ceil(height(part)) + GAP, 0)
      const cards = own.map(part => ({ part, id: part.dataset.message, now: needs(part) }))
      let above = cards.reduce((sum, card) => sum + card.now + GAP, 0)        // what the cards over this one need
      const fits = above - GAP <= room
      el.toggleAttribute('data-scrolls', !fits)
      const messages = [...log.querySelectorAll('[data-k-exchange]')]
      const view = log.getBoundingClientRect().bottom
      let at = messages.length
      let limit = room
      for (const card of fits ? cards.toReversed() : []) {
        at = Math.min(messages.findIndex(m => m.dataset.requestId === card.id), at - 1)
        const box = messages[at]?.getBoundingClientRect()
        above -= card.now + GAP
        const end = Math.max(box ? Math.min(box.bottom - chat.top - top, view - chat.top - top, limit) : limit, above + card.now)
        card.top = Math.min(box ? Math.max(box.top - chat.top - top, above) : end, end - card.now)
        card.height = end - card.top
        limit = card.top - GAP
      }
      let end = 0
      for (const { part, top, height } of cards) {
        part.style.marginBlockStart = fits ? top - end + 'px' : ''
        part.style.minBlockSize = fits ? height + 'px' : ''
        end = top + height + GAP
      }
    }
    place()
    // An answer that grows takes the chat to its end in the same round of notices, and maybe after this one: the cards
    // are placed once more behind it, before anything is drawn.
    let again
    const watch = new ResizeObserver(() => {                    // the transcript takes every change of the window too
      place()
      again?.disconnect()
      const inside = log.querySelector('.k-exchange__q-text')
      if (!inside) return
      again = new ResizeObserver(() => { again.disconnect(); place() })
      again.observe(inside)
    })
    for (const part of [...own.flatMap(card => [...card.children]), ...others, log, ...log.children, lamp]) if (part) watch.observe(part)
    log.addEventListener('scroll', place, { passive: true })
    return () => {
      watch.disconnect()
      again?.disconnect()
      log.removeEventListener('scroll', place)
    }
  }, [parts])
  return column
}
