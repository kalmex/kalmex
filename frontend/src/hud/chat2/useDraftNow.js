// A draft saved in Gmail can be deleted or sent there, and Kalmex's line under the answer went on saying "Saved". So
// Gmail is asked when the line is drawn and whenever the person comes back to this page: they left it to look at the draft.
import { useEffect, useState } from 'react'

const known = new Map()         // action id -> 'gone' | 'sent': final, never asked again

/** 'gone', 'sent' or null for the saved draft of this action. */
export function useDraftNow(action, mine, backend) {
  const asks = !!(mine && backend && action?.tool === 'save_draft' && action.state === 'done')
  const id = action?.action_id
  const [became, setBecame] = useState(() => known.get(id) || null)
  useEffect(() => {
    if (!asks || known.has(id)) return undefined
    let active = true, asking = false
    const ask = async () => {
      if (asking || known.has(id) || document.visibilityState === 'hidden') return
      asking = true
      try {
        const got = await backend.json(`/brain/v2/actions/${encodeURIComponent(id)}/draft`)
        if (got?.became) { known.set(id, got.became); if (active) setBecame(got.became) }
      } catch { /* the line stays as it is */ } finally { asking = false }
    }
    ask()
    document.addEventListener('visibilitychange', ask)
    window.addEventListener('focus', ask)
    return () => { active = false; document.removeEventListener('visibilitychange', ask); window.removeEventListener('focus', ask) }
  }, [asks, id, backend])
  return asks ? became || known.get(id) || null : null
}
