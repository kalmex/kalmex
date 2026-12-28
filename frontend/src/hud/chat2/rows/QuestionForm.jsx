import { useId } from 'react'
import { Button, Choice, Data, Field, Hint, Stack, Picks, Pick, WindowFoot, QuietButton } from '@kalmex/ui/react'

// Keep custom text separately so opening a box cannot submit the previously pressed option.
export function response(row) {
  return (row?.custom ? row.text : row?.option)?.trim() || ''
}

/** Chat and plan questions share one set of controls. The caller owns the submission route. */
export function QuestionForm({ fields, title, given, setGiven, send, defaults, t, testid, busy, closed, repair, refresh, asked }) {
  const id = useId()
  const chat = testid === 'chat2-ask'
  // The answer ends with the question itself: the buttons stand under those words, the form does not ask a second time (26 Dec 2026).
  // The question stays the name of the buttons for who does not see the page
  const said = fields.length === 1 && /[?\u061f]["')*_\s]*$/.test(asked || '')
  // Current forms need one answer per row. Older plans can delegate blank rows.
  const ready = fields.some((_, i) => response(given[i])) &&
    fields.every((field, i) => (!given[i]?.custom && field.free === undefined) || response(given[i]))
  return (
    <Stack data-testid={chat ? 'chat2-ask-fields' : testid} role={title || !chat ? 'group' : undefined}
      aria-label={title || (chat ? undefined : t('hud.work.needs.label'))}>
      {title && <Data of="model">{title}</Data>}
      {fields.map(({ key, label, options = [], kind, free }, index) => {
        const question = label?.trim() || title || key
        const row = given[index] || {}
        const name = `${id}-question-${index}`
        const update = patch => setGiven(now => ({ ...now, [index]: { ...now[index], ...patch } }))
        const choose = value => update({ custom: false, option: value })
        const fallback = !options.length && repair?.(kind)
        const box = !options.length || row.custom
        return (
          <Stack key={key} data-testid={`${testid}-need`} role="group" aria-labelledby={name}>
            <Data of="model" id={name} hidden={said || undefined} data-testid={chat ? 'chat2-ask-field' : `${testid}-question`}>
              {question}
            </Data>
            {closed ? <Data of="person">{response(row)}</Data> : fallback || <>
              {options.length > 5 ? (
                <Choice label={t('hud.work.needs.choose')} aria-describedby={name} value={row.custom ? '' : row.option || ''}
                  options={options.map(value => ({ value, label: value, data: chat ? 'model' : 'business' }))}
                  disabled={busy} empty={t('hud.work.needs.choose')} searchLabel={t('hud.work.needs.search')}
                  noMatch={t('ws.settings.noMatch')} onChange={choose} data-wrap-value="" data-testid={`${testid}-list`} />
              ) : null}
              {options.length && (options.length <= 5 || free) ? (
                <Picks aria-labelledby={name}>
                  {options.length <= 5 && options.map((option, i) => {
                    const selected = !row.custom && row.option === option
                    return <Pick key={i} on={selected} disabled={busy} data-testid={`${testid}-option`} data-field={index} data-index={i}
                      onClick={() => choose(selected ? '' : option)}>
                      <Data of={chat ? 'model' : 'business'}>{option}</Data>
                    </Pick>
                  })}
                  {free && <Pick on={!!row.custom} disabled={busy} data-testid={`${testid}-other`} aria-expanded={!!row.custom}
                    onClick={() => update({ custom: !row.custom, option: '' })}>{t('hud.chat2.questionOther')}</Pick>}
                </Picks>
              ) : null}
              {box && <Field label={t(chat ? 'hud.chat2.formAnswerBox' : 'hud.work.needs.box')} aria-labelledby={name} data-testid={`${testid}-input`}
                type={['date', 'time'].includes(kind) ? kind : 'text'} data-field={index} data-need={key}
                value={row.text || ''} disabled={busy} onChange={e => update({ text: e.target.value, custom: true })}
                onKeyDown={e => {
                  if (e.key === 'Enter' && !e.nativeEvent?.isComposing && ready && !refresh) {
                    e.preventDefault()
                    send()
                  }
                }} />}
            </>}
          </Stack>
        )
      })}
      {!closed && <WindowFoot plain away={defaults ? <QuietButton disabled={busy} data-testid={chat ? 'chat2-just-pick' : `${testid}-pick`}
        onClick={defaults}>{t(refresh ? 'hud.work.needs.refresh' : chat ? 'hud.chat2.justPick' : 'hud.work.needs.pick')}</QuietButton> : null}>
        {fields.length && !refresh ? <Button compact variant="main" data-testid={`${testid}-send`}
          disabled={busy || !ready} aria-busy={busy || undefined} onClick={send}>{t('hud.chat2.questionSend')}</Button> : null}
      </WindowFoot>}
      {!closed && chat && defaults && <Hint data-testid="chat2-form-elsewhere">{t('hud.chat2.formElsewhere')}</Hint>}
    </Stack>
  )
}
