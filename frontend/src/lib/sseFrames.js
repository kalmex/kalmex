// Shared fetch stream framing and reconnection delay for chat and live updates.

/** Split server-sent event text into complete events and the unfinished rest. A comment (": keepalive") is no event. */
export function parseEvents(buffer) {
  const frames = String(buffer || '').split(/\r?\n\r?\n/)
  const rest = frames.pop()
  const events = []
  for (const frame of frames) {
    const data = frame.split(/\r?\n/).filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n')
    if (!data) continue
    try { events.push(JSON.parse(data)) } catch { /* a broken frame is skipped, the next one carries on */ }
  }
  return { events, rest }
}

/** The wait before reconnect number `attempt` (0, 1, 2 ...): 1, 2, 4, 5, 5 ... seconds. */
export function backoff(attempt, limit = 5000) {
  return Math.min(limit, 1000 * 2 ** Math.max(0, attempt))
}
