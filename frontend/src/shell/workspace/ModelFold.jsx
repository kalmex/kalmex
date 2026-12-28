import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, Hint, KeyValue, Note } from '@kalmex/ui/react'
import { choosable, contextText, kindName, providerRows, providerWord, speedText, warningLines, whyText } from './modelChoice.js'
import { keyWord } from './keyWord.js'

const rate = value => value > 0 && value < 1 && Number.isInteger(value * 100) ? value.toFixed(2) : String(value)

export function Fold({ id, name, word, open, toggle, state, action, children }) {
  const heading = useId()
  return (
    <div role="group" aria-labelledby={heading} data-ai-row={id} data-state={word} data-open={String(open)}>
      <div data-fold-heading="">
        <Button variant="ghost" compact aria-labelledby={heading} aria-expanded={open} onClick={toggle}>
          <strong id={heading}>{name}</strong>
          {state}
        </Button>
        {action}
      </div>
      {open ? children : null}
    </div>
  )
}

function ModelLine({ m, setting, held, blocked, using, allowed, open, toggle, busy, onUse }) {
  const { t } = useTranslation()
  const why = m.retired ? t('models.why.retired') : m.unknown ? t('ws.ai.state.new')
    : !held ? t('models.why.no_key') : blocked || whyText(t, setting, 'conversation', m.id, 'person')
      || (!allowed ? t('models.why.cannot_run') : '')
  const active = using === m.id && !why
  const status = m.retired ? t('models.why.retired') : m.unknown ? t('models.fold.new')
    : !held ? '' : why ? t('models.fold.unavailable') : active ? t('ws.ai.local.inUse') : ''
  const p = m.prices
  const price = p?.input != null && p?.output != null
    ? t('models.fold.pair', { input: rate(p.input), output: rate(p.output) }) : ''
  const speed = speedText(t, setting, 'conversation', m.id)
  const context = contextText(t, m)
  const recommended = setting.kinds.filter(k => k.honoured && k.recommended === m.id).map(k => kindName(t, k.kind))
  const warnings = why || active ? [] : warningLines(t, setting, 'conversation', m.id, 'person')
  const label = m.label || m.id
  return (
    <>
      <div data-model={m.id} data-using={active || undefined} data-dim={!!why || undefined}>
        <Button variant="ghost" compact aria-expanded={open} aria-label={label} data-line-data="business" onClick={toggle}>
          <strong><Data of="business">{label}</Data></strong>
          <span data-purpose="">{m.good_for ? <Data of="business">{m.good_for}</Data> : null}</span>
          <span data-rate="">{price}</span>
        </Button>
        {why || active ? <span data-model-state="">{status}</span>
          : <Button compact disabled={busy} aria-label={t('ws.ai.local.useNamed', { model: label })} onClick={() => onUse(m.id)}>{t('ws.ai.local.use')}</Button>}
      </div>
      {open ? <div data-model-detail="">
        {why ? <Note>{why}</Note> : null}
        {m.retires_on ? <Note>{t('ws.ai.state.retiringOn', { date: m.retires_on })}</Note> : null}
        {recommended.length ? <KeyValue label={t('models.fold.recommended')}>{recommended.join(', ')}</KeyValue> : null}
        {speed ? <KeyValue label={t('models.col.speed')}>{speed}</KeyValue> : null}
        {context ? <KeyValue label={t('models.col.context')}>{context}</KeyValue> : null}
        {price ? <KeyValue label={t('models.fold.tokens')}>{t('models.fold.tokenWords')}</KeyValue> : null}
        {warnings.map(w => <Note key={w.code}>{w.text}</Note>)}
      </div> : null}
    </>
  )
}

export function ModelFold({ provider, setting, live, ai, testing, using, open, toggle, action, children, busy, onUse }) {
  const { t } = useTranslation()
  const [detail, setDetail] = useState(null)
  const [showOlder, setMore] = useState(null)
  const { provider: id, held, name } = provider
  const { current, older } = providerRows(setting, live, id, using)
  const more = showOlder ?? older.some(m => m.id === using && !m.retired)
  const server = ai?.keys?.[id]
  const word = keyWord({ held, testing, server })
  const failure = providerWord(ai, id, { connected: held })
  const reason = ['rejected', 'no_credit', 'not_allowed'].includes(word) ? word
    : failure === 'rejected' ? 'rejected' : failure === 'noCredit' ? 'no_credit' : ''
  const blocked = held && reason ? t(`ws.ai.keyState.${reason}`) : ''
  const state = !held ? t('models.fold.count', { n: current.length })
    : reason ? t(`models.fold.${reason}`) : word === 'ok' ? t('ws.ai.row.ready') : t(`models.fold.${word}`)
  const allowed = new Set(choosable(setting, 'conversation', 'person'))
  const renderLine = (m) => <ModelLine key={m.id} m={m} setting={setting} held={held} blocked={blocked} using={using}
    allowed={allowed.has(m.id)} busy={busy} onUse={onUse} open={detail === m.id} toggle={() => setDetail(detail === m.id ? null : m.id)} />
  return (
    <Fold id={id} name={<Data of="business">{name}</Data>} word={held ? reason || word : 'noKey'} open={open} toggle={toggle} action={action}
      state={<span data-key-state={held && reason ? reason : word}>{state}</span>}>
      {children}
      {blocked ? <Note>{blocked}</Note> : null}
      {current.length || older.length ? <div data-model-head="">
        <span>{t('models.col.model')}</span><span data-purpose="">{t('models.fold.good')}</span><span>{t('models.fold.usd')}</span>
      </div> : <Hint>{t('ws.ai.nothingToChoose')}</Hint>}
      {current.map(renderLine)}
      {older.length ? <Button variant="ghost" compact data-older="" aria-expanded={more} onClick={() => setMore(!more)}>
        {more ? t('models.fold.hide') : t('models.fold.older', { count: older.length })}
      </Button> : null}
      {more ? older.map(renderLine) : null}
    </Fold>
  )
}
