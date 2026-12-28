// The person's own account security, on the owner's kit parts: a window opened
// from the Businesses window with three places, each its own window with Back
// and X: two-step sign-in (the ways in, add one, remove one, new recovery codes), the devices signed in now
// (sign out one, sign out everywhere) and the ways this person signs in. Removing a way in, making new
// recovery codes and signing out everywhere each ask first in a kit dialog. Times are in the business's
// zone and the person's date format (formats); recovery codes show in two columns, so they fit a phone.
import { refusalOf } from '../backend/refusal.js'
import { useCallback, useEffect, useState } from 'react'
import { usePlaces } from '../places/Places.jsx'
import { useTranslation } from 'react-i18next'
import { Data, Window, Text, Hint, Button, Cluster, Note, Menu, MenuItem, Table, TableRow, FormRow, Dialog, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { Problems } from '../ui/pieces.jsx'
import { TwoStepSteps, RecoveryCodes } from '../screens/TwoStep.jsx'
import { factorLabel } from '../account/accountSecurity.js'

/** A question before something that cannot be taken back: what happens, Yes (the main action) and Keep. */
function Ask({ id, title, what, yes, busy, onYes, onClose }) {
  const { t } = useTranslation()
  return (
    <Dialog id={id} title={title} onClose={onClose} data-testid={`${id}-dialog`}>
      <Text>{what}</Text>
      <WindowFoot plain away={<QuietButton onClick={onClose}>{t('ws.biz.cancel')}</QuietButton>}>
        <Button variant="main" vanish={false} disabled={busy} aria-busy={busy ? 'true' : undefined} onClick={onYes}>{yes}</Button>
      </WindowFoot>
    </Dialog>
  )
}

/** `place`: which of the three is open ('two-step' | 'devices' | 'methods'); without one, the list of them. */
export function SecurityWindow({ place }) {
  const { t } = useTranslation()
  const { open, leaveTo, onBack, onClose } = usePlaces()
  const { auth } = useAuth()
  const { client, formats } = useWorkspace()
  const [level, setLevel] = useState(null)
  const [state, setState] = useState(null)
  const [signIns, setSignIns] = useState(null)
  const [methods, setMethods] = useState(null)
  const [adding, setAdding] = useState(false)
  const [codes, setCodes] = useState([])
  const [asking, setAsking] = useState(null)          // null | { remove: factor } | 'codes' | 'everywhere'
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState('')

  const load = useCallback(async () => {
    try {
      const [lv, st, list, user] = await Promise.all([auth.twoStep.level(), client.security(), client.signIns(), auth.user()])
      setState(st)
      setSignIns(list)
      setMethods([...new Set(((user && user.identities) || []).map((i) => i.provider))])
      if (!lv.ok) throw lv.error
      setLevel(lv)
    } catch (e) {
      setLevel(null)
      setProblems([refusalOf(t, e, 'refusal.fallback.securityLoad')])
    }
  }, [auth, client])
  useEffect(() => { load() }, [load])

  async function act(key, fn) {
    setBusy(key); setProblems([])
    try { await fn(); await load() } catch (e) { setProblems([refusalOf(t, e, 'refusal.fallback.securityChange')]) } finally { setBusy(''); setAsking(null) }
  }
  const factors = (level && level.factors) || []
  const second = level && level.current === 'aal2'
  const required = !!(state && state.required_here)
  const when = (at) => `${formats.date(at)} ${formats.time(at)}`
  const country = (code) => (formats.countryName(code) || t('sec.signIns.somewhere'))
  const device = (x) => x.device || t('sec.signIns.unknownDevice')
  useEffect(() => { setAdding(false); setCodes([]) }, [place])

  if (place === 'two-step') {
    return (
      <div data-testid="security-window" data-security="two-step">
        <Window id="security-two-step" title={t('sec.twoStep.title')} onBack={onBack} onClose={onClose}>
          <Problems items={problems} />
          {!level && !problems.length ? <Note>{t('sec.signIns.loading')}</Note> : null}
          {codes.length ? (
            // the new codes alone, so the window stays on the screen and its X and Back in view on a phone
            <RecoveryCodes codes={codes} onDone={() => setCodes([])} />
          ) : level ? (
            <>
              <Cluster>
                <Text>{factors.length ? t('sec.twoStep.chipOn') : t('sec.twoStep.chipOff')}</Text>
                {required ? <Hint>{t('sec.twoStep.required')}</Hint> : null}
              </Cluster>
              {factors.length ? (
                <Table cols="minmax(0, 1fr) auto" end label={t('sec.twoStep.title')} data-testid="two-step-ways">
                  {factors.map((f) => (
                    <TableRow key={f.id}>
                      <span data-wrap="">{factorLabel(f, t, when)}</span>
                      {second && (!required || factors.length > 1)
                        ? <Button variant="ghost" vanish={false} disabled={!!busy} onClick={() => setAsking({ remove: f })}>{t('sec.twoStep.remove')}</Button>
                        : <span />}
                    </TableRow>
                  ))}
                </Table>
              ) : null}
              {adding ? (
                <TwoStepSteps hasWay={factors.length > 0} onCancel={() => setAdding(false)} onDone={() => { setAdding(false); load() }} />
              ) : (!factors.length || second) ? (
                <Cluster><Button variant={factors.length ? 'secondary' : 'main'} vanish={false} onClick={() => setAdding(true)}>{factors.length ? t('sec.twoStep.add') : t('sec.twoStep.turnOn')}</Button></Cluster>
              ) : <Note>{t('sec.twoStep.confirmFirst')}</Note>}
              {factors.length && second && !adding ? (
                <FormRow label={t('sec.codes.title')}
                  action={<Button variant="ghost" vanish={false} disabled={!!busy} onClick={() => setAsking('codes')}>{t('sec.codes.new')}</Button>}>
                  <Text>{t('sec.codes.left', { count: (state && state.recovery_codes_left) || 0 })}</Text>
                </FormRow>
              ) : null}
            </>
          ) : null}
        </Window>
        {asking && asking.remove ? (
          <Ask id="remove-way" title={t('sec.twoStep.removeAsk', { name: factorLabel(asking.remove, t, when) })} what={t('sec.twoStep.removeWhat')}
            yes={t('sec.twoStep.remove')} busy={!!busy} onClose={() => setAsking(null)}
            onYes={() => act(`remove:${asking.remove.id}`, async () => {
              const r = await auth.twoStep.remove(asking.remove.id)
              if (!r.ok) throw refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' })
            })} />
        ) : null}
        {asking === 'codes' ? (
          <Ask id="new-codes" title={t('sec.codes.newAsk')} what={t('sec.codes.newWhat')} yes={t('sec.codes.make')} busy={!!busy}
            onClose={() => setAsking(null)} onYes={() => act('codes', async () => setCodes(await client.recoveryCodes()))} />
        ) : null}
      </div>
    )
  }

  if (place === 'devices') {
    return (
      <div data-testid="security-window" data-security="devices">
        <Window id="security-devices" title={t('sec.signIns.title')} onBack={onBack} onClose={onClose}>
          <Problems items={problems} />
          {signIns === null && !problems.length ? <Note>{t('sec.signIns.loading')}</Note> : null}
          {signIns?.length === 0 && !problems.length && <Note>{t('sec.signIns.empty')}</Note>}
          {signIns?.length ? <>
          <Table cols="minmax(0, 1fr) auto" end label={t('sec.signIns.title')}>
            {signIns.map((x) => (
              <TableRow key={x.id} data-sign-in={x.current ? 'current' : 'other'}>
                <span data-wrap="">{t('sec.signIns.row', { device: device(x), place: country(x.country), when: when(x.last_seen) })}</span>
                {x.current ? <Hint>{t('sec.signIns.thisDevice')}</Hint> : (
                  <Button variant="ghost" disabled={!!busy} aria-label={t('sec.signIns.endFor', { device: device(x) })}
                    onClick={() => act(`end:${x.id}`, () => client.endSignIn(x.id))}>{t('sec.signIns.end')}</Button>
                )}
              </TableRow>
            ))}
          </Table>
          </> : null}
          <Cluster><Button variant="secondary" vanish={false} onClick={() => setAsking('everywhere')}>{t('sec.everywhere.button')}</Button></Cluster>
        </Window>
        {asking === 'everywhere' ? (
          <Ask id="everywhere" title={t('sec.everywhere.button')} what={t('sec.everywhere.ask')} yes={t('sec.everywhere.yes')} busy={!!busy}
            onClose={() => setAsking(null)} onYes={() => act('everywhere', async () => {
              const r = await auth.signOutEverywhere()
              if (!r.ok) throw refusalOf(t, r.error, 'auth.error.unknown', { source: 'auth' })
            })} />
        ) : null}
      </div>
    )
  }

  if (place === 'methods') {
    return (
      <div data-testid="security-window" data-security="methods">
        <Window id="security-methods" title={t('sec.methods.title')} onBack={onBack} onClose={onClose}>
          <Problems items={problems} />
          {methods ? <Table cols="minmax(0, 1fr)" stack={false} label={t('sec.methods.title')} data-testid="sign-in-ways">
            {(methods.length ? methods : ['email']).map((m) => (
              <TableRow key={m}><span>{t(`sec.methods.${['email', 'google', 'apple'].includes(m) ? m : 'other'}`)}</span></TableRow>
            ))}
          </Table> : !problems.length ? <Note>{t('sec.signIns.loading')}</Note> : null}
        </Window>
      </div>
    )
  }

  return (
    <div data-testid="security-window" data-security="places">
      <Window id="security" title={t('sec.title')} onBack={onBack} onClose={onClose}>
        <Problems items={problems} />
        <Menu label={t('sec.title')}>
          <MenuItem icon="lock" data-security-place="password" onClick={() => leaveTo('/reset')}>{t('auth.field.password')}</MenuItem>
          <MenuItem icon="check" data-security-place="two-step" note={level ? t(factors.length ? 'sec.twoStep.chipOn' : 'sec.twoStep.chipOff') : null}
            onClick={() => open('security:two-step')}>{t('sec.twoStep.title')}</MenuItem>
          <MenuItem icon="phone" data-security-place="devices" note={signIns ? <Data of="business">{String(signIns.length)}</Data> : undefined}
            onClick={() => open('security:devices')}>{t('sec.signIns.title')}</MenuItem>
          <MenuItem icon="person" data-security-place="methods" onClick={() => open('security:methods')}>{t('sec.methods.title')}</MenuItem>
        </Menu>
      </Window>
    </div>
  )
}
