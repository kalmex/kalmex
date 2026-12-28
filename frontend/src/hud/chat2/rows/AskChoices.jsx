// Model questions and plans share QuestionForm. Confirmations stay bound to their own tap route.
import { refusal } from '../../../shell/backend/refusal.js'
import { Refusal } from '../../../shell/ui/refusal.jsx'
import { Data, Button, Cluster, Hint, Pick, Picks, Stack } from '@kalmex/ui/react'
import { QuestionForm, response } from './QuestionForm.jsx'
import { formOpen } from '../requestState.js'
import { WORDS } from '../outgoing.js'
import { noteText } from './Titles.jsx'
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
    const lines = answered.map(({ field, value }) => t('hud.chat2.formAnswerLine', { label: field.label.trim(), value }))
    const askReply = { question: keep, rows: answered.map(({ field }) => field.key), pick }
    if (pick) lines.push(t('hud.chat2.justPick'))
    if (lines.length && onSend(lines.join('\n'), 0, { askReply }) !== false) setSent(round)
  }
  return (
    <div className="hud-kit" data-hud="ask-question">
      <QuestionForm fields={fields} title={title} t={t} given={given} setGiven={setGiven} testid="chat2-ask" asked={asked}
        closed={!canPick || sent === round} send={() => submit(false)}
        defaults={fields.some(f => f.free !== undefined) ? null : () => submit(true)} />
    </div>
  )
}

export function AskChoices({ req, state, options, ask, question, onTap, onSend, onResend, onDiscard, t, formats }) {
  if (ask?.line && !ask.buttons.includes('choices')) {
    const line = t(WORDS[ask.line])
    if (ask.line === 'alreadyAnswered') return <Hint data-testid="chat2-already-answered">{line}</Hint>
    if (ask.line === 'tapGone') return <Hint data-testid="chat2-tap-gone">{line}</Hint>
    if (ask.line === 'choiceSent') return <Hint data-testid="chat2-choice-sent">{line}</Hint>
    if (ask.line === 'sending') return (
      <Cluster data-testid="chat2-choice-sending"><Hint>{line}</Hint>
        <ItemButtons item={ask.of} buttons={ask.buttons} onResend={onResend} onDiscard={onDiscard} t={t} /></Cluster>
    )
    // the person's choice was not sent, or no reply came: a refusal of their own step, with its buttons
    const refused = ask.line === 'notSent' ? refusal(t, WORDS.notSent) : refusal(t, WORDS.noReply)
    return (
      <Refusal value={refused} box="cluster" data-testid="chat2-choice-failed">
        <ItemButtons item={ask.of} buttons={ask.buttons} onResend={onResend} onDiscard={onDiscard} t={t} />
      </Refusal>
    )
  }
  if (options && ask?.buttons.includes('choices')) {
    const noteId = (option) => (option.note ? `chat2-note-${options.formId}-${option.index}` : undefined)
    // a choice about no item ("Not now") stands after the items
    const inOrder = [...options.options.filter(o => o.note), ...options.options.filter(o => !o.note)]
    return (
      <div className="hud-kit" data-hud="ask-choices">
        <Stack>
          <Picks label={req.answer.text} data-testid="chat2-choice-rows">
            {inOrder.map(option => (
              <Pick key={option.index} data-testid="chat2-choice" data-index={option.index} data-purpose={options.purpose} onClick={() => onTap(req.id, option.index)}
                {...(option.note ? { 'aria-describedby': noteId(option) } : {})}
                note={option.note ? <span id={noteId(option)} data-testid="chat2-choice-note" dir="auto">{noteText(option.note, t, formats)}</span> : null}>
                <Data of="model">{option.label}</Data></Pick>
            ))}
          </Picks>
          {ask.line === 'tapFailed' ? <Hint data-testid="chat2-tap-failed">{t(WORDS.tapFailed)}</Hint> : null}
        </Stack>
      </div>
    )
  }
  if (req.answer.form && !options && question) {
    return <QuestionFields question={question} onSend={onSend} t={t} keep={req.id} asked={req.answer.text} />
  }
  if (req.answer.kind === 'ask' && req.answer.form && !options && formOpen(state, req.id)) {
    return <Hint data-testid="chat2-form-elsewhere">{t('hud.chat2.formElsewhere')}</Hint>
  }
  return null
}
