// A Connect pressed inside a chat comes back to that chat, and the request that waited for it is sent again by itself
// (owner, 16 Dec: "after I connect it I land on a new chat instead of going back here"). Two small notes in this tab:
// FROM, where the press was made, until the provider's page answers; AGAIN, the request to repeat once the chat is back.
const FROM = 'kalmex.connections.from'
const CALENDAR = 'kalmex.connections.calendar'
const AGAIN = 'kalmex.connections.again'
const KEPT_MS = 15 * 60 * 1000      // an older press has nothing to do with a connection made now

const store = () => { try { return globalThis.sessionStorage || null } catch { return null } }
const take = (key) => {
  const s = store()
  try {
    const kept = JSON.parse(s?.getItem(key) || 'null')
    s?.removeItem(key)
    return kept && Date.now() - kept.at < KEPT_MS && kept.cid ? kept : null
  } catch { return null }
}
const keep = (key, value) => { try { store()?.setItem(key, JSON.stringify({ ...value, at: Date.now() })) } catch { /* blocked storage: the connection still works */ } }

/** The press: `rid` is the request to send again; left out when its own card goes on by itself. */
export const pressedInChat = (cid, rid = null, taskId = null) => { if (cid) keep(FROM, { cid, rid, taskId }) }

// The sign-in leaves the page: what the person typed and chose on a draft waits for them in this tab.
const DRAFT = 'kalmex.connections.draft'
export const keepDraft = (cid, id, { client, text }) => keep(DRAFT, { cid, id, client, text })
export function keptDraft(id) {
  try {
    const kept = JSON.parse(store()?.getItem(DRAFT) || 'null')
    return kept && kept.id === id && Date.now() - kept.at < KEPT_MS ? kept : null
  } catch { return null }
}

// Closing the window without leaving for sign-in must not arm a later, unrelated connection.
export function leftConnections() { take(FROM) }

/** After the provider's page: the chat to open, or null. `connected` false keeps nothing to repeat. */
export function backToChat(connected) {
  if (!connected) return null
  const from = take(FROM)
  if (from?.taskId) keep(CALENDAR, { cid: from.cid, taskId: from.taskId })
  if (from?.rid) keep(AGAIN, { cid: from.cid, rid: from.rid })
  return from ? from.cid : null
}

export function calendarIn(cid) {
  const note = take(CALENDAR)
  return note?.cid === cid ? note.taskId : null
}

/**
 * Both retry controls select a saved request from this chat. Only a deliberate press
 * may repeat an older question. Wait for replay before consuming the automatic retry.
 */
export function againIn(cid, requests, explicit) {
  let rid = explicit
  if (!rid) {
    try {
      const note = JSON.parse(store()?.getItem(AGAIN) || 'null')
      if (note?.cid !== cid || (requests && !requests[note.rid])) return null
    } catch { return null }
    rid = take(AGAIN)?.rid
  }
  if (!requests) return rid || null
  const asked = requests[rid]
  if (!asked?.message || (!explicit && Object.values(requests).some(r => r.seq > asked.seq))) return null
  return rid
}
