// The messages a chat keeps in this browser until they are delivered (the new chat's outbox, B3 fix round 4, and the
// old chat's) hold the person's own words. Signing out forgets them: the next person on this
// browser never finds them, and nothing of them is posted under another sign-in. Losing a business forgets that business's.

export const OUTBOX_PREFIX = 'kalmex.chat2.outbox.'
export const OLD_OUTBOX_PREFIX = 'kalmex.chat.outbox.'

function browserStorage() {
  try { return globalThis.localStorage || null } catch { return null }
}

/** Remove every kept outbox from `storage` (this browser's by default), or only those of one business. Returns how many
 *  were removed. */
export function forgetKeptOutboxes(storage = browserStorage(), business = null) {
  if (!storage) return 0
  try {
    const keys = []
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i)
      if (key && (key.startsWith(OUTBOX_PREFIX) || key.startsWith(OLD_OUTBOX_PREFIX))) keys.push(key)
    }
    const going = business ? keys.filter((key) => (storage.getItem(key) || '').includes(`"business":"${business}"`)) : keys
    for (const key of going) storage.removeItem(key)
    return going.length
  } catch {
    return 0                       // storage disabled: there is nothing kept
  }
}
