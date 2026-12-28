import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Bar, Button, Data, IconButton, Popover, Stack, Text } from '@kalmex/ui/react'

// Use the kit's list focus behavior so Tab can continue past either edge.
const focusMeter = panel => panel.querySelector('button')

export function ConversationMeter({ meter }) {
  const { t } = useTranslation()
  const anchor = useRef(null)
  const [open, setOpen] = useState(false)
  const percent = Number.isFinite(meter?.percent) ? meter.percent : 0
  const close = () => {
    setOpen(false)
    anchor.current?.focus({ preventScroll: true })
  }
  const label = t('hud.chat2.contextFill', { percent })
  // only the circle: its arc is the fill; the number comes with the pointer (title) or a press (the panel)
  return <div data-meter-control>
    <Button ref={anchor} variant="ghost" compact data-testid="chat-meter" aria-label={label} title={label}
      aria-expanded={open} onClick={() => open ? close() : setOpen(true)}>
      <svg className="k-meter-ring" width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="9" className="k-meter-track" />
        <circle cx="12" cy="12" r="9" pathLength="100"
          strokeDasharray={`${Math.min(percent, 100)} 100`} transform="rotate(-90 12 12)" />
      </svg>
    </Button>
    {open && anchor.current ? <Popover anchor={anchor.current} label={label} initialFocus={focusMeter} onClose={close} data-testid="meter-detail">
      <Stack>
        <Bar><Text>{label}</Text><IconButton icon="close" label={t('kit.window.close')} onClick={close} /></Bar>
        <Text>{t('hud.chat2.contextHelp')}</Text>
        {meter?.summarizing ? <Text>{t('hud.chat2.contextSummarizing')}</Text> : null}
        {meter?.summarized_upto_seq ? <Text>{t('hud.chat2.contextSummarized', { message: meter.summarized_upto_seq })}</Text> : null}
      </Stack>
      {meter?.summary ? <div className="k-pop__list" tabIndex={0} aria-label={t('hud.chat2.contextSummary')}>
        <Text><Data of="model" style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{meter.summary}</Data></Text>
      </div> : null}
    </Popover> : null}
  </div>
}
