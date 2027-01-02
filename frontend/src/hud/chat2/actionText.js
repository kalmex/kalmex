// Keys only.
const states = 'mixed done unknown waiting waiting_approval pending approved running rejected expired failed blocked not_available paused asked stopped'.split(' ')
const actor = { rejected: ['declined', 'declinedOther'], expired: ['expired', 'expired'], stopped: ['stopped', 'stopped'] }

export const homeLines = [['needs_you', 'attention', 'hud.actions.waiting'], ['finished_since', 'done', 'hud.actions.finished'],
  ['failed_since', 'failed', 'hud.actions.failed']]

export function actionText(code, row = {}) {
  const mine = row.mine === true
  const ofOther = !mine && ['pending', 'waiting_approval', 'asked'].includes(code)
  let by = actor[code]?.[mine ? 0 : 1]
  if (code === 'done' && row.group === 'done' && ['done', 'sent'].includes(row.outcome)) {
    by = ['request', 'approval', 'rule', 'colleague'].includes(row.allowed_by) ? row.allowed_by : row.allowed_by ? 'unrecorded' : null
    if (!mine && by && !['unrecorded', 'colleague'].includes(by)) by += 'Other'
  }
  if (code === 'unknown') by = 'unknown'
  return {
    chip: row.needs_you ? 'needs' : ({ done: 'done', failed: 'failed', not_confirmed: 'paused' })[row.group] || 'info',
    state: states.includes(code) ? code + (ofOther ? '.other' : '') : null,
    by: row.readable ? by || null : null,
  }
}

export function outcomeWord(t, row) {
  const { state } = actionText(row.state, row)
  return t(state ? `ws.actions.state.${state}` : `ws.actions.group.${row.group}`)
}
