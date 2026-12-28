// The asking and failing parts of a request (chat screen slice 1, DESIGN Part 3), drawn inside the request's one
// exchange window as kit ExchangeParts with no frame of their own (S28 - CHAT-EXCHANGE-WINDOW: before, each was a glass
// card). The window turns gold while an approval in it waits (RequestRow.jsx):
//   FailedCard     the error part: the red label, the state chip, the plain words, Retry (secondary) and Remove
//                  (ghost) where the look of its place gives them
// ApprovalCard   the approval part with Approve and Reject (until the action window of B7 takes it) and its
//                  recipients drawn byte for byte as they will be sent (RecipientBox.jsx)
// Every posting control is drawn only from the look of its place (outgoing.js), and acts only as that look says.
import { useEffect, useState } from 'react'
import { refusal, refusalOf } from '../../../shell/backend/refusal.js'
import { Refusal } from '../../../shell/ui/refusal.jsx'
import { useConnectionSignIn } from '../../../shell/workspace/useConnectionSignIn.js'
import { Bar, Button, Chip, Cluster, Data, ExchangePart, Hint, Label, Lead, List, Meta, Stack, Text, WindowFoot, QuietButton } from '../../../lib/kit.js'
import { actionOutcome } from '../actionOutcome.js'
import { WORDS } from '../outgoing.js'
import { RecipientBox } from './RecipientBox.jsx'
import { TitleSlot } from './Titles.jsx'

/** The words of a kind of action that can be always allowed, from the translation file by the kind's key; a
 *  kind the file has no words for is never named (the card does not offer it). */
function kindWords(t, kind) {
  if (typeof kind !== 'string' || !/^[a-z_]+$/.test(kind)) return null
  const said = t(`hud.chat2.always.${kind}`, { defaultValue: '' })
  return said || null
}

/** The lines about a standing permission, under an approved card or the receipt of what it let through: that the person
 *  always allowed this kind from the card (or that the setting was not saved), and that an action ran because the kind is
 *  always allowed. `approval`: the decided card's state; `allowedBy`: the receipt's own `allowed_by`. */
export function StandingLines({ approval, allowedBy, t }) {
  const out = []
  const always = approval?.always
  const what = kindWords(t, always?.kind)
  if (always && what) {
    out.push(always.saved === true
      ? <Hint key="always" data-wrap data-testid="chat2-always-saved">{t('hud.chat2.alwaysSaved', { what })}</Hint>
      : <Hint key="always" data-wrap data-testid="chat2-always-not-saved">{t('hud.chat2.alwaysNotSaved', { what })}</Hint>)
  }
  if (allowedBy?.by === 'rule') {
    const ruleWhat = kindWords(t, String(allowedBy.rule_id || '').replace(/^mode:/, ''))
    if (ruleWhat) out.push(<Hint key="rule" data-wrap data-testid="chat2-done-by-rule">{t('hud.chat2.doneByRule', { what: ruleWhat })}</Hint>)
  }
  return out.length ? <>{out}</> : null
}

/** The approved error card: `words` its plain line, `chip` the state words, `children` its buttons and extra lines. */
export function FailedCard({ words, chip, children, ...rest }) {
  return (
    <ExchangePart kind="failed" aria-label={chip} {...rest}>
      {/* the request's record says it failed: a state of the record, read politely (a refusal of the person's own
          action is the shared refusal part, an alert) */}
      <Stack role="status">
        <Bar><Label tone="bad">{words.title}</Label><Chip state="failed">{chip}</Chip></Bar>
        <Text>{words.text}</Text>
        {children}
      </Stack>
    </ExchangePart>
  )
}

/** The stored text always names the absolute date. The relative day follows the business's
 *  midnight boundaries even when a tab stays open overnight or replays an earlier request. */
function ApprovalSummary({ approval, t }) {
  const { summary, date_hint: hint } = approval
  const [, redraw] = useState(0)
  const now = Date.now()
  const tomorrow = hint && now >= hint.before && now < hint.from
  const today = hint && now >= hint.from && now < hint.until
  const next = tomorrow ? hint.from : today ? hint.until : hint?.before
  useEffect(() => {
    if (!Number.isFinite(next) || next <= now || next - now > 2147483647) return
    const timer = setTimeout(() => redraw(n => n + 1), next - now)
    return () => clearTimeout(timer)
  }, [next, now])
  const lines = summary.split('\n')
  if ((tomorrow || today) && Number.isInteger(hint.line) && lines[hint.line]) {
    lines[hint.line] = t(tomorrow ? 'hud.chat2.tomorrow' : 'hud.chat2.today') + lines[hint.line]
  }
  return <Data of="model" block data-testid="chat2-approval-summary" data-hud="approval-summary">{lines.join('\n')}</Data>
}

/** One open approval of a request: the gold card (B3's approval line in the approved look). `at` is its place's look.*/
export function ApprovalCard({ workspaceRole, approval, at, onDecide, canAlways = false, t }) {
  if (approval.decided || (approval.state && approval.state !== 'pending')) {
    return (
      <div data-testid="chat2-approval-outcome" data-approval-id={approval.approval_id}>
        {approval.closed_reason ? <Text>{actionOutcome(t, approval, workspaceRole)}</Text> : <Cluster>
          <TitleSlot title={approval.title} t={t} />
          <Chip state="info">
            {actionOutcome(t, approval, workspaceRole)}
          </Chip>
        </Cluster>}
        <StandingLines approval={approval} t={t} />
      </div>
    )
  }
  return (
    <ExchangePart kind="ask" data-testid="chat2-approval" data-approval-id={approval.approval_id} aria-label={t('chat.card.approvalTitle')}>
        <Stack>
          <Bar><Label tone="gold">{t('chat.card.approvalTitle')}</Label><Chip state="needs">{t('chat.card.state.pending')}</Chip></Bar>
          <Hint data-wrap>{actionOutcome(t, at.other ? { state: 'awaiting_other' } : { ...approval, state: 'pending' }, workspaceRole)}</Hint>
          <div dir="auto" data-testid="chat2-approval-title"><Lead><TitleSlot title={approval.title} t={t} /></Lead></div>
          {/* what is approved, in the action's own words (its draft, its time), and the line of the outside content
              read before it, built by the backend's code (S18 - HELD-ACTION-CARD D3)*/}
          {typeof approval.summary === 'string' && approval.summary ? (
            <ApprovalSummary approval={approval} t={t} />
          ) : null}
          {typeof approval.note === 'string' && approval.note ? (
            <Hint data-wrap dir="auto" data-testid="chat2-approval-note"><Data of="model">{approval.note}</Data></Hint>
          ) : null}
          <RecipientBox recipients={approval.recipients} t={t} />
          {at.buttons.includes('approve') || at.buttons.includes('reject') ? (
            <WindowFoot plain away={at.buttons.includes('reject') ? <QuietButton data-testid="chat2-reject" disabled={!!at.disabled}
              onClick={() => onDecide(approval.approval_id, false)}>{t('hud.chat2.reject')}</QuietButton> : null}>
              {at.buttons.includes('approve') ? <Button variant="main" vanish={false} data-testid="chat2-approve" disabled={!!at.disabled}
                onClick={() => onDecide(approval.approval_id, true)}>{t('hud.chat2.approve')}</Button> : null}
            </WindowFoot>
          ) : null}
          {/* the standing permission of this card's kind: offered only when the backend sent it with the card
              (the kind's own rule, never after outside text) and the person is an owner or admin; one call approves and
              sets the kind to automatic */}
          {canAlways && at.buttons.includes('approve') && kindWords(t, approval.standing?.kind) ? (
            <Cluster>
              <Button variant="ghost" vanish={false} data-testid="chat2-always-allow" disabled={!!at.disabled}
                onClick={() => onDecide(approval.approval_id, true, true)}>
                {t('hud.chat2.alwaysAllow', { what: kindWords(t, approval.standing.kind) })}
              </Button>
            </Cluster>
          ) : null}
          {at.line === 'decideFailed' ? <Refusal value={refusal(t, WORDS.decideFailed)} data-testid="chat2-decide-failed" /> : null}
          {at.line === 'alreadyDecided' ? <Hint data-testid="chat2-decide-already">{t(WORDS.alreadyDecided)}</Hint> : null}
          {at.line === 'decideGone' ? <Hint data-testid="chat2-decide-gone">{t(WORDS.decideGone)}</Hint> : null}
          {at.line === 'decideUnseen' ? <Hint data-testid="chat2-decide-unseen">{t(WORDS.decideUnseen)}</Hint> : null}
        </Stack>
    </ExchangePart>
  )
}

export function ReconnectAction({ notice, refused, onReconnect, t }) {
  const { busy, error, open } = useConnectionSignIn(() => onReconnect(notice.connection_id))
  const problem = refusal(t, refused ? 'hud.chat2.reconnectMail' : 'hud.chat2.reconnectWork')
  return (
    <div>
      <Refusal value={problem} box="stack" data-testid={refused ? "chat2-answer-text" : undefined}>
        <Cluster>
          <Button compact variant="secondary" disabled={busy} onClick={open} data-testid="chat2-reconnect">{t('ws.conn.reconnect')}</Button>
        </Cluster>
      </Refusal>
      {error ? <Refusal value={refusalOf(t, error, 'hud.chat2.reconnectFailed', { source: 'connection' })} /> : null}
    </div>
  )
}
