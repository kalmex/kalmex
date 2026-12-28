// The orb's one state, from today's activity and the open chat's signal (priority order of the brief).
// step: the running step's title while reading (shown instead of the reading word), else ''.
export function orbPhase({ activity = {}, chat = {}, now = Date.now() } = {}) {
  const phase = chat.writing ? 'writing'
    : activity.state === 'thinking' || chat.reading ? 'reading'
    : chat.approvalsOpen > 0 ? 'waiting'
    : chat.finishedAt > 0 && now >= chat.finishedAt && now - chat.finishedAt < 2400 ? 'done' : 'idle'
  return { phase, ticks: phase === 'reading' ? Math.min(8, chat.steps || 0) : 0,
    lit: phase === 'reading' ? Math.min(8, chat.stepsDone || 0) : 0,
    step: phase === 'reading' && typeof chat.readingStep === 'string' ? chat.readingStep.trim() : '' }
}
