import { useState } from 'react'

const paths = {
  decide: id => `/brain/v2/actions/${encodeURIComponent(id)}/decide`,
  change: id => `/brain/v2/actions/${encodeURIComponent(id)}/change`,
  undo: id => `/brain/v2/actions/${encodeURIComponent(id)}/undo`,
  job: id => `/brain/v2/actions/${encodeURIComponent(id)}/job`,
}

// What "Always do this" covers (the server's STANDING, services/mind/actions.py). Never infer it from a title, a prefix, or
// the contents of a field.
const bulk = new Set(['create_task', 'update_task', 'add_calendar_block', 'remember'])

// Lock the exact snapshot even across a layout change. A new action.changed snapshot
// replaces it. No response from a POST can change the displayed fields or the outcome.
const pending = new WeakSet()
const refused = new WeakSet()

export function useActionPosts(actions, mine, backend) {
  const [, redraw] = useState(0)
  async function post(action, operation, body) {
    if (!mine || pending.has(action)) return
    pending.add(action)
    refused.delete(action)
    redraw(n => n + 1)
    try {
      const response = await backend.request(paths[operation](action.action_id), {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, // a yes counts for the card on this screen, by its mark
        body: JSON.stringify(operation === 'decide' ? { ...body, seen: action.seen } : body),
      })
      if (!response.ok) throw new Error()
      return await response.json?.().catch(() => null)
    } catch {
      pending.delete(action)
      refused.add(action)
      redraw(n => n + 1)
    }
  }
  const waiting = actions.filter(a => a.state === 'waiting')
  const eligible = waiting.filter(a => bulk.has(a.tool) && !a.fields.some(f => f.key === 'earlier'))          // what may be there already has a yes of its own
  return { post, eligible, waiting, pending: a => pending.has(a), error: a => refused.has(a) }
}
