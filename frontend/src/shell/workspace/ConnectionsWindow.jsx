// The open business's connections: one row per connected account, then one row per service that no account
// holds yet. A row says only what a person needs to see: the account's address and the signs of what it holds. That it
// is connected is the normal case, so nothing says it; a row says something only when it needs the person (Reconnect
// for lost access, Check now for a problem that signing in again does not fix). The whole row opens to what the account
// is used for, a word or two each, and Disconnect (owner's remark of 26 Dec 2026: no explaining texts on a screen).
// What is true of an account comes from the backend (backend/services/connectors/registry.py) and is drawn from
// accountRows and abilityWords (connectionsClient.js), by key. Members see no button (the backend and the database
// check it again). Whoever may not see which accounts are connected (everyone but an owner; an admin sees the accounts
// they connected themselves) gets one line, the same whether or not an account exists (`reason: owner_only` of GET
// /connections). A token is never shown or held here: Connect sends the browser to the provider, which sends it back to
// /connections/return (ConnectionReturn.jsx). Behind the feature flag `connections`.
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, Window, Hint, Chip, Button, Cluster, FormRow, Menu, MenuFold, MenuItem, Note, ProviderMark, useKalmex, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { leftConnections } from '../../lib/connectFromChat.js'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { config } from '../config.js'
import { Problems, Refusal, RefusalText } from '../ui/pieces.jsx'
import { accountRows, createConnectionsClient, openConnectionSignIn, isReason, noticeRefusal, noticeText, offersReconnect,
  providerName, providerAsks, reasonRefusal, serviceMark, serviceWords, stateChip, takeNotice } from './connectionsClient.js'
import { refusal, refusalOf } from '../backend/refusal.js'
import { GoogleSetup } from './GoogleSetup.jsx'

// one connected account
function AccountRow({ provider, item, services, owner, canChange, busy, act, client, onChanged, problem }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [unreachable, setUnreachable] = useState(false)
  useEffect(() => { if (problem) setOpen(true) }, [problem])
  const reason = item.status !== 'connected' && isReason(item.status_reason) ? item.status_reason : ''   // a reason code the backend sends
  const lost = offersReconnect(item)              // lost access only; a problem is not fixed by signing in again
  const account = item.account_name || item.label
  const user = account.slice(0, account.indexOf('@') + 1)       // a long address goes on in a second line after its @
  const names = services.map(({ service }) => t(`ws.conn.service.${service.key}`)).join(', ')
  const reconnect = () => act(`reconnect:${item.id}`, () => client.reconnect(item.id), (r) => openConnectionSignIn(r.authorize_url))
  const check = () => act(`check:${item.id}`, () => client.check(item.id), onChanged)
  const disconnect = (force) => act(`disconnect:${item.id}`, () => client.disconnect(item.id, { force }), onChanged,
    (e) => { if (e.code === 'revoke_unreachable') { setUnreachable(true); return true } return false })
  const action = !canChange || item.status === 'connected' ? null : lost ? (
    <Button variant="main" compact disabled={!!busy} onClick={reconnect}>
      {busy === `reconnect:${item.id}` ? t('ws.conn.opening') : t('ws.conn.reconnect')}</Button>
  ) : (
    <Button variant="ghost" compact disabled={!!busy} onClick={check}>
      {busy === `check:${item.id}` ? t('ws.conn.checking') : t('ws.conn.check')}</Button>
  )
  return (
    <MenuFold id={`account-${item.id}`} data-connection={item.id} data-state={item.status} data-wrap-name="" open={open} onToggle={setOpen}
      icon={<ProviderMark provider={provider.provider} />} label={account} title={<Data of="person">{user}<wbr />{account.slice(user.length)}</Data>} action={action}
      note={item.status === 'connected' ? services.map(({ service }) => <ProviderMark key={service.key} provider={serviceMark(provider.provider, service.key)} />)
        : lost && action ? null : <Chip state={stateChip(item.status)}>{t(`ws.conn.state.${item.status}`)}</Chip>}>
      {reason === 'api_disabled' && provider.setup ? <Hint>{t('ws.conn.setup.switchedOff')}</Hint>
        : reason && !lost ? <Hint><RefusalText value={reasonRefusal(t, reason)} /></Hint> : null}
      {/* on a person's own install the usual cause is Google's 7-day limit for an app in Testing */}
      {config.selfHost && reason === 'revoked_or_expired' ? <Hint>{t('ws.conn.testingApp')}</Hint> : null}
      {services.map(({ service, item: own }) => (
        <FormRow key={service.key} label={t(`ws.conn.service.${service.key}`)} data-service={service.key}>
          <Hint>{serviceWords(service, own, owner).map((key) => t(key)).join(' · ')}</Hint>
        </FormRow>
      ))}
      {!services.length ? <Hint>{t('ws.conn.notRead')}</Hint> : null}
      {canChange && !confirming ? (
        <Cluster><Button variant="ghost" compact disabled={!!busy} onClick={() => setConfirming(true)}>{t('ws.conn.disconnect')}</Button></Cluster>
      ) : null}
      {confirming ? (<>
        <Hint>{t('ws.conn.disconnectSure', { services: names || account })}</Hint>
        <WindowFoot plain role="group" aria-label={t('ws.conn.disconnect')} away={<QuietButton disabled={!!busy} onClick={() => { setConfirming(false); setUnreachable(false) }}>{t('ws.conn.keep')}</QuietButton>}>
          <Button variant="main" compact disabled={!!busy} onClick={() => disconnect(false)}>
            {busy === `disconnect:${item.id}` ? t('ws.conn.disconnecting') : t('ws.conn.disconnectYes')}</Button>
        </WindowFoot>
      </>) : null}
      {unreachable ? (
        <Refusal value={refusal(t, 'ws.conn.revokeUnreachable', { provider: providerName(t, item.provider) })}>
          <Cluster><Button variant="ghost" compact disabled={!!busy} onClick={() => disconnect(true)}>{t('ws.conn.removeAnyway')}</Button></Cluster>
        </Refusal>
      ) : null}
      {problem ? <Problems items={[problem]} /> : null}
    </MenuFold>
  )
}

export function ConnectionsWindow({ onBack, onClose, onView }) {
  const { t } = useTranslation()
  const { toast } = useKalmex()
  const { workspace, backend } = useWorkspace()
  const client = useMemo(() => createConnectionsClient({ backend }), [backend])
  const [view, setView] = useState(null)
  const [problems, setProblems] = useState([])
  const [rowProblem, setRowProblem] = useState({})
  const [busy, setBusy] = useState('')
  const [notice] = useState(() => takeNotice())
  const [bringing, setBringing] = useState(null)      // the service pressed before Google knows this Kalmex: { provider, asks }

  const load = useCallback(async () => {
    try { setView(await client.list()) } catch (e) { setProblems([refusalOf(t, e, 'ws.conn.loadFailed', { source: 'connection' })]) }
  }, [client, t])
  useEffect(() => { load() }, [load])
  useEffect(() => leftConnections, [])      // Back, X or the browser's Back; the way to a provider's page unmounts nothing
  // Share the same service states with the chat underneath, including checks and disconnects.
  useEffect(() => {
    onView?.(view)
    return () => onView?.(null)
  }, [view, onView])
  useEffect(() => { if (notice && notice.kind !== 'failed') toast(noticeText(t, notice)) }, []) // eslint-disable-line react-hooks/exhaustive-deps

  async function act(key, fn, done, handled) {
    setBusy(key); setProblems([]); setRowProblem({})
    try {
      const r = await fn()
      if (done) await done(r)
    } catch (e) {
      if (!(handled && handled(e))) {
        const id = /^(reconnect|check|disconnect):/.test(key) ? key.split(':')[1] : ''
        const refused = refusalOf(t, e, 'ws.conn.notice.failed', { source: 'connection' })
        if (id) setRowProblem({ [id]: refused }); else setProblems([refused])
      }
    } finally { setBusy('') }
  }

  if (!workspace) return null
  const providers = (view && view.providers) || []
  const list = (view && view.connections) || []
  const canChange = !!(view && view.can_change)
  const owner = !!(view && view.owner)
  const hidden = !!(view && view.reason === 'owner_only')      // the one answer for "you may not see this" (never "Not connected")
  const enabled = !!(view && view.enabled)
  if (bringing) {
    const { provider, asks, another } = bringing
    return (
      <div data-testid="connections-window">
        <Window id="connections" title={t('ws.conn.setup.title')} onBack={() => setBringing(null)} onClose={onClose}>
          <GoogleSetup setup={provider.setup} another={another} onAway={() => setBringing(null)} onSave={async (app) => {
            await client.saveApp(app)
            openConnectionSignIn((await client.start(provider.provider, asks)).authorize_url)
          }} />
        </Window>
      </div>
    )
  }
  return (
    <div data-testid="connections-window">
      <Window id="connections" title={t('ws.conn.title')} onBack={onBack} onClose={onClose}>
        <Problems items={problems} />
        {view === null && problems.length ? <Cluster><Button variant="ghost" disabled={!!busy} data-testid="connections-retry"
          onClick={() => { setProblems([]); load() }}>{t('ws.conn.retry')}</Button></Cluster> : null}
        <Refusal value={noticeRefusal(t, notice)} />
        {view === null && !problems.length ? <Note>{t('ws.conn.loading')}</Note> : null}
        {view && !enabled ? <Note>{t('ws.conn.comingSoon')}</Note> : null}
        {hidden ? <div data-line="ws.conn.ownerOnly"><Note>{t('ws.conn.ownerOnly')}</Note></div>
          : view && !canChange ? <Note>{t('ws.conn.readOnly')}</Note> : null}
        {enabled && !providers.length && !hidden ? <Note>{t('ws.conn.noProviders')}</Note> : null}
        {providers.map((provider) => {
          const rows = accountRows(provider, list)
          const name = providerName(t, provider.provider)
          const canBring = canChange && enabled && !!provider.setup          // an own server: the business brings its own app
          const canConnect = canChange && enabled && (provider.configured || canBring)
          const start = (key, asks) => !provider.configured ? setBringing({ provider, asks }) : act(`start:${key}`, () => client.start(provider.provider, asks), (r) => openConnectionSignIn(r.authorize_url))
          return (
            <section key={provider.provider} data-provider={provider.provider} aria-label={name}>
              {canChange && !provider.configured && !canBring ? <Note>{t('ws.conn.notSetUp', { provider: name })}</Note> : null}
              {!hidden && !rows.accounts.length && !rows.open.length ? <Note>{t('ws.conn.noServices')}</Note> : null}
              <Menu label={name}>
                {rows.accounts.map(({ item, services }) => (
                  <AccountRow key={item.id} provider={provider} item={item} services={services} owner={owner} canChange={canChange}
                    busy={busy} act={act} client={client} onChanged={load} problem={rowProblem[item.id]} />
                ))}
                {canConnect ? rows.open.map((service) => (
                  <MenuItem key={service.key} data-service={service.key} disabled={!!busy} icon={<ProviderMark provider={serviceMark(provider.provider, service.key)} />}
                    aria-label={t('ws.conn.connectService', { service: t(`ws.conn.service.${service.key}`) })}
                    go note={busy === `start:${service.key}` ? t('ws.conn.opening') : t('ws.conn.connect')}
                    onClick={() => start(service.key, canBring ? providerAsks(provider) : service.asks || [service.key])}>{t(`ws.conn.service.${service.key}`)}</MenuItem>
                )) : null}
                {canConnect && rows.connected ? (
                  <MenuItem icon="plus" disabled={!!busy} data-testid={`add-account-${provider.provider}`} onClick={() => canBring ? setBringing({ provider, asks: providerAsks(provider), another: true }) : start(provider.provider, providerAsks(provider))}>
                    {busy === `start:${provider.provider}` ? t('ws.conn.opening') : t('ws.conn.addAccount', { provider: name })}</MenuItem>
                ) : null}
                {canBring && provider.configured && !rows.connected ? (
                  <MenuItem icon="settings" disabled={!!busy} data-testid="google-app" onClick={() => setBringing({ provider, asks: providerAsks(provider) })}>
                    {t('ws.conn.setup.app')}</MenuItem>
                ) : null}
              </Menu>
            </section>
          )
        })}
      </Window>
    </div>
  )
}
