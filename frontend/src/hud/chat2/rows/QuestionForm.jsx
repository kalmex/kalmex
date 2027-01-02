import { useId } from 'react'
import { Button, Choice, Data, Field, Hint, Stack, Picks, Pick, WindowFoot, QuietButton } from '@kalmex/ui/react'

// Keep custom text separately so opening a box cannot submit the previously pressed option.
export function response(row) {
  return (row?.custom ? row.text : row?.option)?.trim() || ''
}

/** The questions of an answer with their choices. The caller sends what was chosen. */
export function QuestionForm({ fields, title, given, setGiven, send, defaults, t, closed, asked }) {
  const id = useId()
  // The answer ends with the question itself: the buttons stand under those words, the form does not ask a second time.
  // The question stays the name of the buttons for who does not see the page
  const said = fields.length === 1 && /[?\u061f]["')*_\s]*$/.test(asked || '')
  // Current forms need one answer per row. A form without the mark of its own words may leave some to Kalmex.
  const ready = fields.some((_, i) => response(given[i])) &&
    fields.every((field, i) => (!given[i]?.custom && field.free === undefined) || response(given[i]))
  return (
    <Stack data-testid="chat2-ask-fields" role={title ? 'group' : undefined} aria-label={title || undefined}>
      {title && <Data of="model">{title}</Data>}
      {fields.map(({ key, label, options = [], kind, free }, index) => {
        const question = label?.trim() || title || key
        const row = given[index] || {}
        const name = `${id}-question-${index}`
        const update = patch => setGiven(now => ({ ...now, [index]: { ...now[index], ...patch } }))
        const choose = value => update({ custom: false, option: value })
        const box = !options.length || row.custom
        return (
          <Stack key={key} data-testid="chat2-ask-need" role="group" aria-labelledby={name}>
            <Data of="model" id={name} hidden={said || undefined} data-testid="chat2-ask-field">
              {question}
            </Data>
            {closed ? <Data of="person">{response(row)}</Data> : <>
              {options.length > 5 ? (
                <Choice label={t('hud.work.needs.choose')} aria-describedby={name} value={row.custom ? '' : row.option || ''}
                  options={options.map(value => ({ value, label: value, data: 'model' }))}
                  empty={t('hud.work.needs.choose')} searchLabel={t('hud.work.needs.search')}
                  noMatch={t('ws.settings.noMatch')} onChange={choose} data-wrap-value="" data-testid="chat2-ask-list" />
              ) : null}
              {options.length && (options.length <= 5 || free) ? (
                <Picks aria-labelledby={name}>
                  {options.length <= 5 && options.map((option, i) => {
                    const selected = !row.custom && row.option === option
                    return <Pick key={i} on={selected} data-testid="chat2-ask-option" data-field={index} data-index={i}
                      onClick={() => choose(selected ? '' : option)}>
                      <Data of="model">{option}</Data>
                    </Pick>
                  })}
                  {free && <Pick on={!!row.custom} data-testid="chat2-ask-other" aria-expanded={!!row.custom}
                    onClick={() => update({ custom: !row.custom, option: '' })}>{t('hud.chat2.questionOther')}</Pick>}
                </Picks>
              ) : null}
              {box && <Field label={t('hud.chat2.formAnswerBox')} aria-labelledby={name} data-testid="chat2-ask-input"
                type={['date', 'time'].includes(kind) ? kind : 'text'} data-field={index} data-need={key}
                value={row.text || ''} onChange={e => update({ text: e.target.value, custom: true })}
                onKeyDown={e => {
                  if (e.key === 'Enter' && !e.nativeEvent?.isComposing && ready) {
                    e.preventDefault()
                    send()
                  }
                }} />}
            </>}
          </Stack>
        )
      })}
      {!closed && <WindowFoot plain away={defaults ? <QuietButton data-testid="chat2-just-pick" onClick={defaults}>{t('hud.chat2.justPick')}</QuietButton> : null}>
        {fields.length ? <Button compact variant="main" data-testid="chat2-ask-send" disabled={!ready} onClick={send}>{t('hud.chat2.questionSend')}</Button> : null}
      </WindowFoot>}
      {!closed && defaults && <Hint data-testid="chat2-form-elsewhere">{t('hud.chat2.formElsewhere')}</Hint>}
    </Stack>
  )
}
