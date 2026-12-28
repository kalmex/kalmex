// The one hook every screen that shows a registry item uses to stay current (S123 - LIVE-L3, live channel design 4.1):
//
//   useLive(['chats.chats'], reread)
//
// `kinds` are registry item keys (backend/services/registry/stores.json, the `live` notes); `reread` is the screen's
// own read, the same one it makes when it opens. When something of those kinds changes, the reader (liveChannel.js,
// one per business, mounted by WorkspaceProvider) calls reread() again, with no argument: a note carries no data, and
// whatever the screen shows comes from its own read with the person's own rights. Folded: a burst of notes gives a
// screen at most one read per 300 ms, and the last note is never dropped. Guard G15 checks that every screen part an
// item names in `screens` calls useLive with that item's key, or shows the item's one record, which does.
// `chat`: the screen shows this one chat, so a note that names another chat is not for it.
import { createContext, createElement, useContext, useEffect, useRef } from 'react'

/** The open business's reader (WorkspaceProvider provides it; null outside a business). */
export const LiveContext = createContext(null)

export function LiveProvider({ reader, children }) {
  return createElement(LiveContext.Provider, { value: reader || null }, children)
}

export function useLive(kinds, reread, invalidate, chat = null) {
  const clear = useRef(invalidate)
  clear.current = invalidate
  const reader = useContext(LiveContext)
  const read = useRef(reread)
  read.current = reread
  const key = [...new Set(kinds || [])].sort().join(' ')
  useEffect(() => {
    if (!reader || !key) return undefined
    return reader.subscribe(key.split(' '), () => read.current(), () => clear.current?.(), chat)
  }, [reader, key, chat])
}
