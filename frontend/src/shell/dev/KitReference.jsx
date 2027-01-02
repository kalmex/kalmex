// Every part of the interface kit in every state, for development only: http://localhost:5173/dev/kit with
// VITE_KALMEX_KIT_REFERENCE=1 (referenceGate.js). Its words stand beside it, so no browser of a person loads them.
import { useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { KalmexProvider, useKalmex, StageBackground, Page, Section, SectionHead, Cluster,
  Button, IconButton, Menu, MenuItem, Table, TableRow, FormRow, Field, Choice, Popover,
  Window, Chip, Panel, Text, Hint } from '@kalmex/ui/react'
import './reference.css'
import WORDS from './words.json'
import { usePreviewState } from './previewState.js'
import { refusal } from '../backend/refusal.js'
import { Refusal, RefusalText, toastRefusal } from '../ui/refusal.jsx'
import { kitMessages } from '../i18n/index.js'

const w = key => WORDS[key]
const STATES = ['default', 'hover', 'pressed', 'focus', 'disabled', 'error', 'loading']

function Samples() {
  const { toast, dismissToast } = useKalmex()
  const [state, setState] = useState('default')
  const [value, setValue] = useState('first')
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const [windowOpen, setWindowOpen] = useState(true)
  const anchor = useRef(null), samples = useRef(null)
  usePreviewState(samples, state, open)
  const disabled = state === 'disabled' || state === 'loading'
  const error = state === 'error', loading = state === 'loading', pressed = state === 'pressed'
  const status = w(`state.${state}`)
  const refused = refusal(w, 'error')       // the error state's sample line, a refusal like any other
  const chip = <Chip state={error ? 'failed' : loading ? 'paused' : 'info'}>{status}</Chip>
  const options = [{ value: 'first', label: w('first') }, { value: 'second', label: w('second') }]
  const act = () => toast(w('saved'))
  // Each sample is a second-level section under the page title. The window sample's own heading differs
  // from the window's title, so the two named regions stay distinguishable.
  const sample = (id, children, title = w(`part.${id}`)) => (<Section title={title} titleId={`reference-${id}`}>
    <div data-reference-part={id} aria-busy={loading || undefined}>{children}</div>
  </Section>)
  return <div ref={samples} data-reference-samples="" data-state={state}><StageBackground /><Page screen data-reference-page="">
    <Section title={w('title')}>
      <Hint>{w('hint')}</Hint>
      <label>{w('state')} <select value={state} onChange={e => { dismissToast(); setState(e.target.value) }} data-reference-state="">
        {STATES.map(value => <option key={value} value={value}>{w(`state.${value}`)}</option>)}
      </select></label>
    </Section>
    <Section>
      {sample('buttons', <Cluster>
        {['main', 'secondary', 'ghost'].map(variant => <Button key={variant} variant={variant} disabled={disabled}
          pressed={pressed} onClick={act}>{loading ? status : w(`button.${variant}`)}</Button>)}
        <IconButton icon="plus" label={w('add')} disabled={disabled} onClick={act} />
      </Cluster>)}
      {sample('list', <Menu label={w('part.list')}><MenuItem icon="business" pressed={pressed} disabled={disabled}
        note={status} onClick={act}>{w('first')}</MenuItem></Menu>)}
      {sample('table', <Table cols="1fr 1fr" label={w('part.table')} head={[w('item'), w('state')]}>
        <TableRow onClick={disabled ? undefined : act} aria-disabled={disabled || undefined}>
          <span>{w('first')}</span>{chip}
        </TableRow></Table>)}
      {sample('form', <FormRow label={w('item')} note={error ? <RefusalText value={refused} /> : status}
        action={<Button disabled={disabled} onClick={act}>{w('save')}</Button>}>
        <Choice label={w('item')} value={value} options={options} onChange={setValue} disabled={disabled} />
      </FormRow>)}
      {sample('field', <><Field label={w('part.field')} value={text} placeholder={w('placeholder')}
        onChange={e => setText(e.target.value)} disabled={disabled} aria-invalid={error} aria-describedby={error ? 'reference-field-error' : undefined} />
        {error && <Refusal value={refused} look="hint" id="reference-field-error" />}</>)}
      {sample('choice', <Choice label={w('part.choice')} value={value} options={options} onChange={setValue} disabled={disabled} />)}
      {sample('popover', <><Button ref={anchor} onClick={() => setOpen(!open)}>{w('open')}</Button>
        {open && <Popover data-reference-overlay="" aria-busy={loading || undefined} anchor={anchor.current} label={w('part.popover')} onClose={() => setOpen(false)}>
          <Cluster><IconButton icon="back" label={w('back')} onClick={() => setOpen(false)} />
            <IconButton icon="close" label={w('close')} onClick={() => setOpen(false)} /></Cluster>
          <Text>{w('first')}</Text><Cluster>{chip}</Cluster>
        </Popover>}</>)}
      {sample('window', windowOpen ? <Window id="reference-window" title={w('part.window')}
        onBack={() => setWindowOpen(false)} onClose={() => setWindowOpen(false)}>
        <Text>{w('first')}</Text><Cluster>{chip}</Cluster>
      </Window> : <Button onClick={() => setWindowOpen(true)}>{w('open')}</Button>, w('part.windowSample'))}
      {sample('header', <SectionHead title={w('first')} state={chip} note={status} />)}
      {sample('status', <Cluster>{['info', 'needs', 'done', 'failed', 'paused'].map(s => <Chip key={s} state={s}>{w(`status.${s}`)}</Chip>)}</Cluster>)}
      {sample('toast', <Button onClick={() => (error ? toastRefusal(toast, refused, 60000) : toast(loading ? status : w('saved'), 60000))}>{w('notice')}</Button>)}
      {sample('empty', <Panel><Text>{error ? <RefusalText value={refused} /> : loading ? status : w('empty')}</Text>
        <Cluster><Button disabled={disabled} onClick={act}>{w('add')}</Button></Cluster></Panel>)}
    </Section>
  </Page></div>
}

export default function KitReference() {
  const { t, i18n } = useTranslation()
  const messages = useMemo(() => kitMessages(t), [t, i18n.language])
  return <KalmexProvider lang={i18n.language} messages={messages}><Samples /></KalmexProvider>
}
