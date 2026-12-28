import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { KalmexProvider, useKalmex, StageBackground, Page, Section, SectionHead, Cluster,
  Button, IconButton, Menu, MenuItem, Table, TableRow, FormRow, Field, Choice, Popover,
  Window, Chip, Panel, Text, Hint, Select, usePreviewState } from '@kalmex/ui/react'
import './reference.css'
import { refusal } from '../backend/refusal.js'
import { Refusal, RefusalText, toastRefusal } from '../ui/pieces.jsx'
import { kitMessages } from '../i18n/index.js'

export const STATES = ['default', 'hover', 'pressed', 'focus', 'disabled', 'error', 'loading']

function Samples() {
  const { t, i18n } = useTranslation()
  const { prefs, setPrefs, toast, dismissToast } = useKalmex()
  const [state, setState] = useState('default')
  const [value, setValue] = useState('first')
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const [windowOpen, setWindowOpen] = useState(true)
  const anchor = useRef(null), samples = useRef(null)
  usePreviewState(samples, state, open)
  useEffect(() => {
    if (prefs && prefs.lang !== i18n.language) setPrefs({ lang: i18n.language, dir: 'auto' })
  }, [prefs, i18n.language, setPrefs])
  const disabled = state === 'disabled' || state === 'loading'
  const error = state === 'error', loading = state === 'loading', pressed = state === 'pressed'
  const status = t(`reference.state.${state}`)
  const refused = refusal(t, 'reference.error')       // the error state's sample line, a refusal like any other
  const chip = <Chip state={error ? 'failed' : loading ? 'paused' : 'info'}>{status}</Chip>
  const options = [{ value: 'first', label: t('reference.first') }, { value: 'second', label: t('reference.second') }]
  const act = () => toast(t('reference.saved'))
  // Each sample is a second-level section under the page title. The window sample's own heading differs
  // from the window's title, so the two named regions stay distinguishable.
  const sample = (id, children, title = t(`reference.part.${id}`)) => (<Section title={title} titleId={`reference-${id}`}>
    <div data-reference-part={id} aria-busy={loading || undefined}>{children}</div>
  </Section>)
  return <div ref={samples} data-reference-samples="" data-state={state}><StageBackground /><Page screen data-reference-page="">
    <Section title={t('reference.title')}>
      <Hint>{t('reference.hint')}</Hint>
      <Cluster>
        <Select label={t('reference.language')} value={i18n.language} options={[
          { value: 'en', label: t('reference.english') }, { value: 'he', label: t('reference.hebrew') }
        ]} onChange={e => i18n.changeLanguage(e.target.value)} />
        <Select label={t('reference.state')} value={state} options={STATES.map(value => ({ value, label: t(`reference.state.${value}`) }))}
          onChange={e => { dismissToast(); setState(e.target.value) }} data-reference-state="" />
      </Cluster>
    </Section>
    <Section>
      {sample('buttons', <Cluster>
        {['main', 'secondary', 'ghost'].map(variant => <Button key={variant} variant={variant} disabled={disabled}
          pressed={pressed} vanish={false} onClick={act}>{loading ? status : t(`reference.button.${variant}`)}</Button>)}
        <IconButton icon="plus" label={t('reference.add')} disabled={disabled} vanish={false} onClick={act} />
      </Cluster>)}
      {sample('list', <Menu label={t('reference.part.list')}><MenuItem icon="business" pressed={pressed} disabled={disabled}
        note={status} onClick={act}>{t('reference.first')}</MenuItem></Menu>)}
      {sample('table', <Table cols="1fr 1fr" label={t('reference.part.table')} head={[t('reference.item'), t('reference.state')]}>
        <TableRow dim={disabled} onClick={disabled ? undefined : act} aria-disabled={disabled || undefined}>
          <span>{t('reference.first')}</span>{chip}
        </TableRow></Table>)}
      {sample('form', <FormRow label={t('reference.item')} note={error ? <RefusalText value={refused} /> : status}
        action={<Button disabled={disabled} vanish={false} onClick={act}>{t('reference.save')}</Button>}>
        <Choice label={t('reference.item')} value={value} options={options} onChange={setValue} disabled={disabled} />
      </FormRow>)}
      {sample('field', <><Field label={t('reference.part.field')} value={text} placeholder={t('reference.placeholder')}
        onChange={e => setText(e.target.value)} disabled={disabled} aria-invalid={error} aria-describedby={error ? 'reference-field-error' : undefined} />
        {error && <Refusal value={refused} look="hint" id="reference-field-error" />}</>)}
      {sample('choice', <Choice label={t('reference.part.choice')} value={value} options={options} onChange={setValue} disabled={disabled} />)}
      {sample('popover', <><Button ref={anchor} vanish={false} onClick={() => setOpen(!open)}>{t('reference.open')}</Button>
        {open && <Popover data-reference-overlay="" aria-busy={loading || undefined} anchor={anchor.current} label={t('reference.part.popover')} onClose={() => setOpen(false)}>
          <Cluster><IconButton icon="back" label={t('reference.back')} vanish={false} onClick={() => setOpen(false)} />
            <IconButton icon="close" label={t('reference.close')} vanish={false} onClick={() => setOpen(false)} /></Cluster>
          <Text>{t('reference.first')}</Text><Cluster>{chip}</Cluster>
        </Popover>}</>)}
      {sample('window', windowOpen ? <Window id="reference-window" title={t('reference.part.window')}
        onBack={() => setWindowOpen(false)} onClose={() => setWindowOpen(false)}>
        <Text>{t('reference.first')}</Text><Cluster>{chip}</Cluster>
      </Window> : <Button vanish={false} onClick={() => setWindowOpen(true)}>{t('reference.open')}</Button>, t('reference.part.windowSample'))}
      {sample('header', <SectionHead title={t('reference.first')} state={chip} note={status} />)}
      {sample('status', <Cluster>{['info', 'needs', 'done', 'failed', 'paused'].map(s => <Chip key={s} state={s}>{t(`reference.status.${s}`)}</Chip>)}</Cluster>)}
      {sample('toast', <Button vanish={false} onClick={() => (error ? toastRefusal(toast, refused, 60000) : toast(loading ? status : t('reference.saved'), 60000))}>{t('reference.notice')}</Button>)}
      {sample('empty', <Panel><Text>{error ? <RefusalText value={refused} /> : loading ? status : t('reference.empty')}</Text>
        <Cluster><Button vanish={false} disabled={disabled} onClick={act}>{t('reference.add')}</Button></Cluster></Panel>)}
    </Section>
  </Page></div>
}

export default function KitReference() {
  const { t, i18n } = useTranslation()
  const messages = useMemo(() => kitMessages(t), [t, i18n.language])
  return <KalmexProvider person="kit-reference" messages={messages}><Samples /></KalmexProvider>
}
