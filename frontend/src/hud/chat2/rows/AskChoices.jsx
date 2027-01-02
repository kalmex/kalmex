// The questions of an answer, with their choices (QuestionForm), and the buttons of an item that is on its way.
import { Button, Hint } from '@kalmex/ui/react'
import { QuestionForm, response } from './QuestionForm.jsx'
import { formOpen } from '../requestState.js'
import { useKept } from '../chatKeep.js'

/** What the person can do with an item: the buttons of its look (Retry and Remove when it failed, Remove while held). */
export function ItemButtons({ item, buttons = [], onResend, onDiscard, t }) {
  return (
    <>
      {buttons.includes('retry') ? <Button compact variant="secondary" data-testid="chat2-resend" onClick={() => onResend(item.id)}>{t('hud.chat2.retry')}</Button> : null}
      {buttons.includes('remove') ? <Button compact variant="ghost" data-testid="chat2-discard" onClick={() => onDiscard(item.id)}>{t('hud.chat2.discard')}</Button> : null}
    </>
  )
}

export function QuestionFields({ question, onSend, t, keep = '', asked = '' }) {
  const [given, setGiven] = useKept(`ask:${keep}:given`, {})
  const [sent, setSent] = useKept(`ask:${keep}:sent`, false)
  const { title, fields, round, canPick } = question
  function submit(pick) {
    const answered = fields.map((field, index) => ({ field, value: response(given[index]) })).filter(x => x.value)
    // a question that ends with its own sign gets no colon after it (the server reads both: services/mind/context.py `typed`)
    const lines = answered.map(({ field, value }) => t(/[?!.:]$/.test(field.label.trim()) ? 'hud.chat2.formAnswerAsked' : 'hud.chat2.formAnswerLine',
      { label: field.label.trim(), value }))
    const askReply = { question: keep, rows: answered.map(({ field }) => field.key), pick }
    if (pick) lines.push(t('hud.chat2.justPick'))
    if (lines.length && onSend(lines.join('\n'), { askReply }) !== false) setSent(round)
  }
  return (
    <div className="hud-kit" data-hud="ask-question">
      <QuestionForm fields={fields} title={title} t={t} given={given} setGiven={setGiven} asked={asked}
        closed={!canPick || sent === round} send={() => submit(false)}
        defaults={fields.some(f => f.free !== undefined) ? null : () => submit(true)} />
    </div>
  )
}

export function AskQuestion({ req, state, question, onSend, t }) {
  if (question) return <QuestionFields question={question} onSend={onSend} t={t} keep={req.id} asked={req.answer.text} />
  if (req.answer.kind === 'ask' && req.answer.form && formOpen(state, req.id)) {
    return <Hint data-testid="chat2-form-elsewhere">{t('hud.chat2.formElsewhere')}</Hint>
  }
  return null
}
