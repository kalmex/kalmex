// The first setup with a model on this computer: which model, what it may do, one way on (owner, 27 Dec: no crowd of buttons).
// It looks for the model server by itself. An address is asked only when none answers; the test, the check, another address
// and the server's key have their place in the AI models window (workspace/LocalModelBlock.jsx), which shares these parts.
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Field, Hint, MenuItem, Menu, Note, QuietButton, WindowFoot } from '@kalmex/ui/react'
import { Labelled, Refusal, RefusalText } from '../ui/pieces.jsx'
import { refusal } from '../backend/refusal.js'
import { ModelRows, UseAs, WarnFoot, detectRefusal, stateText, useChatChoice, useLocalModel } from '../workspace/LocalModelBlock.jsx'

export function LocalSetup({ client, away, saved, folding, onSaved }) {
  const { t } = useTranslation()
  const L = useLocalModel(client, { onSaved, look: true })
  const choice = useChatChoice(L)
  const [others, setOthers] = useState(false)
  const [asking, setAsking] = useState(false)              // the address field, only when nothing answers
  const { state, address, found, busy, problem, failed } = L
  const here = found?.state === 'found'
  const chosen = state?.model || ''
  const detect = () => { if (!busy) L.detect() }
  return (
    <div data-setup-local="">
      {state && state.allowed === false ? <Note><RefusalText value={refusal(t, 'ws.ai.local.roleNotAllowed')} /></Note> : null}
      {!here ? <div role="status" data-local-state={found?.state || 'looking'}><Note>{found ? stateText(t, found) : t('ws.ai.local.detecting')}</Note></div> : null}
      {here && !found.count ? <div role="status" data-local-state="empty"><Note>{stateText(t, found)}</Note></div> : null}
      {!here && found && asking ? (
        <Labelled label={t('ws.ai.local.address')}>
          <div data-setup-address="">
            <Field label={t('ws.ai.local.address')} name="local-address" value={address} inputMode="url" spellCheck={false}
              onChange={(e) => L.setAddress(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); detect() } }} />
            <Button variant="secondary" disabled={!!busy || !address.trim()} aria-busy={busy === 'detect' ? 'true' : undefined} onClick={detect}>
              {busy === 'detect' ? t('ws.ai.local.detecting') : t('ws.ai.local.detect')}</Button>
          </div>
        </Labelled>
      ) : !here && found ? <div><QuietButton onClick={() => setAsking(true)}>{t('ws.ai.local.anotherAddress')}</QuietButton></div> : null}
      {here && found.count ? (
        <Labelled label={t('ws.ai.local.offered')}>
          <div data-setup-models="">
            {found.models.length ? <ModelRows models={found.models} chosen={chosen} busy={busy} label={t('ws.ai.local.offered')} onUse={L.use} />
              : <Note>{t('ws.ai.local.noneOffered')}</Note>}
            {found.other.length ? <Menu label={t('ws.ai.local.others')}>
              <MenuItem aria-expanded={others} onClick={() => setOthers((v) => !v)} note={String(found.other.length)}>{t('ws.ai.local.others')}</MenuItem></Menu> : null}
            {others ? <ModelRows models={found.other} chosen={chosen} busy={busy} label={t('ws.ai.local.others')} onUse={L.use} /> : null}
          </div>
          {found.cloud_left_out ? <Hint>{t('ws.ai.local.cloudLeftOut', { count: found.cloud_left_out })}</Hint> : null}
        </Labelled>
      ) : null}
      <Refusal value={detectRefusal(t, found)} data-local-state="refused" />
      <Refusal value={problem} data-local-problem="" />
      {failed ? <div data-setup-failed=""><Refusal value={failed.refused} data-local-test="failed" data-code={failed.code} />
        <QuietButton disabled={!!busy} onClick={L.test}>{t('ws.ai.local.testAgain')}</QuietButton></div> : null}
      {chosen && here ? <UseAs L={L} choice={choice} foot={false} /> : null}
      {choice.warning ? <WarnFoot L={L} choice={choice} /> : (
        <WindowFoot plain away={away}>
          <Button variant="main" type="submit" vanish={false} disabled={!saved || !!busy || folding}>{t('selfHost.open')}</Button>
        </WindowFoot>
      )}
    </div>
  )
}
