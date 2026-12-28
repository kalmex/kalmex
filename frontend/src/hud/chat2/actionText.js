import { canManage } from '../../components/account/roles.js'

// Keys only. Work lifecycle and action outcomes are distinct even when a worker finishes normally.
const states = 'mixed done unknown waiting waiting_approval pending approved running rejected expired failed blocked not_available paused asked stopped waiting_info'.split(' ')
const permissions = ['paused', 'mode_off', 'switched_off', 'month_budget', 'not_allowed', 'needs_the_owner']
const actor = { rejected: ['declined', 'declinedOther'], expired: ['expired', 'expired'], stopped: ['stopped', 'stopped'] }

export const homeLines = [['needs_you', 'attention', 'hud.actions.waiting'], ['finished_since', 'done', 'hud.actions.finished'],
  ['failed_since', 'failed', 'hud.actions.failed']]

export function actionText(code, role, row = {}) {
  const manage = canManage(role)
  const mine = row.mine === true
  const ofOther = !mine && ['pending', 'waiting_approval', 'asked', 'waiting_info'].includes(code)
  let by = actor[code]?.[mine ? 0 : 1]
  if (code === 'done' && row.group === 'done' && row.kind !== 'work' && ['done', 'sent'].includes(row.outcome)) {
    by = ['request', 'approval', 'rule', 'colleague'].includes(row.allowed_by) ? row.allowed_by : row.allowed_by ? 'unrecorded' : null
    if (!mine && by && !['unrecorded', 'colleague'].includes(by)) by += 'Other'
  }
  if (code === 'unknown') by = 'unknown'
  const readable = row.readable === true
  return {
    chatLink: readable && row.chat,
    approval: mine && code === 'pending',
    always: mine && code === 'pending' && manage,
    stop: readable && row.can_stop === true,
    decide: readable && row.can_decide === true ? row.control : null,
    chip: row.needs_you ? 'needs' : ({ done: 'done', failed: 'failed', not_confirmed: 'paused' })[row.group] || 'info',
    chat: 'chat.actionOutcome.' + code + (manage && permissions.includes(code) ? '.manage' : ''),
    state: states.includes(code) ? code + (ofOther ? '.other' : '') : null,
    by: row.readable ? by || null : null,
    waiting: !row.can_decide ? 'hud.work.theirs' : null,
    failure: row.readable && row.failure_code === 'usage_unavailable' ? row.failure_code : null,
  }
}

export function outcomeWord(t, row) {
  const { state } = actionText(row.state, null, row)
  return t(state ? `ws.actions.state.${state}` : `ws.actions.group.${row.group}`)
}
