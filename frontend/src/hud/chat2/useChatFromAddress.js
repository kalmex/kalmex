// /chat?open=<chat>&request=<message>: the chat an address names (a card of the deck, the history, a share), opened once
// and taken out of the address, on the computer's chat and the phone's.
import { useEffect } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { wantsChat } from '../../lib/chatOutcome.js'

export function useChatFromAddress(rt) {
  const { pathname, search, state } = useLocation()
  const navigate = useNavigate()
  useEffect(() => {
    // The runtime's first resume must settle before a deck link selects the chat.
    if (!rt.cid && rt.status !== 'closed') return
    const cid = wantsChat(search)
    if (pathname !== '/chat' || !cid) return
    const asked = new URLSearchParams(search)
    const requestId = asked.get('request')
    asked.delete('open')
    asked.delete('request')
    navigate(pathname + (String(asked) && '?' + asked), { replace: true, state })
    void rt.actions.openChat(cid, requestId)
  }, [rt.actions, rt.cid, rt.status, pathname, search]) // eslint-disable-line react-hooks/exhaustive-deps
}
