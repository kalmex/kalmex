import { canManage } from '../../components/account/roles.js'
import { actionCodeOf } from './requestState.js'

// the reasons whose repair an owner or admin can make: they read how
const permissions = ['paused', 'mode_off', 'switched_off', 'month_budget', 'not_allowed', 'needs_the_owner']

export function savedSummary(record) {
  const said = record.told || record
  return record.kind === 'record' && actionCodeOf(said) === 'done' && said.outcome === 'done' &&
    typeof record.summary === 'string' ? record.summary.trim() : ''
}

export function actionOutcome(t, record, role) {
  const said = record.told || record
  const code = actionCodeOf(said)
  const saved = savedSummary(record)
  if (saved) return saved
  const fallback = t('chat.actionOutcome.fallback')
  if (typeof code !== 'string' || !/^[a-z_]+$/.test(code)) return fallback
  return t(`chat.actionOutcome.${code}${canManage(role) && permissions.includes(code) ? '.manage' : ''}`, { defaultValue: fallback })
}

/** Use only the provider receipt. A draft and an uncertain outcome have no sent message link. */
export function gmailLink({ kind, told }) {
  if (kind !== 'send' || !told || actionCodeOf(told) !== 'done' || told.outcome !== 'sent') return null
  const { mailbox, gmail_id: id } = told
  if (typeof mailbox !== 'string' || !/^[^@\s]+@[^@\s]+$/.test(mailbox)) return null
  if (typeof id !== 'string' || !/^[a-zA-Z0-9_-]+$/.test(id)) return null
  return `https://mail.google.com/mail/u/?authuser=${encodeURIComponent(mailbox)}#sent/${id}`
}
