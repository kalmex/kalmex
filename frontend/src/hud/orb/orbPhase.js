// The orb's one state, from what Kalmex is doing and the open chat's signal (in this order of priority).
export function orbPhase({ activity = {}, chat = {}, now = Date.now() } = {}) {
  const phase = chat.writing ? 'writing'
    : activity.state === 'thinking' || chat.reading ? 'reading'
    : chat.finishedAt > 0 && now >= chat.finishedAt && now - chat.finishedAt < 2400 ? 'done' : 'idle'
  return { phase }
}
