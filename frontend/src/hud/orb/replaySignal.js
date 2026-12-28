// Read-only provenance, separate from chat state, rendering, delivery and storage.
// Weak keys let closed chats be collected. Only the stream's existing ready boundary is used.
import { requestCompleted } from '../chat2/requestState.js'
const provenance = new WeakMap()
export const replayOf = state => provenance.get(state)

export function observeReplay() {
  let boundary = Infinity
  let states = new Map()
  let replay = Object.freeze({ live: {}, finishedAt: 0 })
  return (state, frame, now = Date.now()) => {
    if (!frame || typeof frame !== 'object') { provenance.set(state, replay); return }
    if (frame.type === 'ready') {
      boundary = frame.after
      states = new Map(Object.entries(state.requests || {}).map(([id, request]) => [id, request.state]))
    }
    const id = frame.request_id
    if (id) {
      // a drop comes only from a writer at work now (P4A-SPEC D3, D5), like its words: it never marks the request as
      // replayed, so the orb keeps writing over newer words and reads (never stands by) until a retry's first words
      const live = typeof frame.seq === 'number' ? frame.seq > boundary : frame.type === 'text' || frame.type === 'drop'
      const current = state.requests?.[id]?.state
      const changed = states.get(id) !== current
      states.set(id, current)
      replay = Object.freeze({
        live: { ...replay.live, [id]: live },
        finishedAt: live && changed && frame.type === 'request.state' && requestCompleted(state.requests?.[id])
          ? now : replay.finishedAt,
      })
    }
    provenance.set(state, replay)
  }
}
