import { refusal, refusalKey, refusalOf } from '../backend/refusal.js'
// The open business's connected accounts, through the shell's backend client (it names
// the person and the open business on every request).
//
//   createConnectionsClient({ backend })
//   client.list()                        -> { providers, connections, can_change, owner, reason, enabled }
//                                           providers: [{ provider, configured, revocable,
//                                                         services: [{ key, tools, read_only, serves, reads, writes,
//                                                                      asks }] }]
//                                           serves: 'owner' (its tools read only for the business's owners) or
//                                           'everyone'; reads: the ids of the connections its tools read; writes: the
//                                           one its acting tool writes to (or null); asks: what its Connect asks for
//   client.start(provider, services)     -> { authorize_url }            owners and admins; the connection is named
//                                                                         after the account that signs in
//   client.saveApp({ id, secret })       the business's own Google app on an own server (GoogleSetup.jsx); no secret: the
//                                                                         one kept stays
//   client.reconnect(id)                 -> { authorize_url }            one click, the same connection; it asks only
//                                                                         for what needs reconnecting
//   client.complete({ state, code, error }) -> { outcome, connection }   the provider's answer, back in the app
//   client.check(id)                     -> { connection }               any member: check it now
//   client.disconnect(id, { force })
//
// The provider sends the browser to the backend's return address, which hands its answer on in the URL
// fragment of /connections/return (a fragment never reaches a server). readReturn() reads it.

import { keepWay } from '../places/places.js'

const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export function providerName(t, provider) {
  return t(`ws.conn.provider.${provider}`)
}

export function openConnectionSignIn(url) {
  keepWay()
  globalThis.location.assign(url)
}

export function createConnectionsClient({ backend }) {
  return {
    list: () => backend.json('/connections'),
    start: (provider, services) => backend.json('/connections/start', send('POST', { provider, services })),
    saveApp: ({ id, secret }) => backend.json('/workspace/connections', send('PUT', { values: {
      GOOGLE_OAUTH_CLIENT_ID: id, ...(secret ? { GOOGLE_OAUTH_CLIENT_SECRET: secret } : {}) } })),
    reconnect: (id) => backend.json(`/connections/${encodeURIComponent(id)}/reconnect`, { method: 'POST' }),
    complete: (answer) => backend.json('/connections/oauth/complete', send('POST', answer)),
    check: (id) => backend.json(`/connections/${encodeURIComponent(id)}/check`, { method: 'POST' }),
    disconnect: (id, { force = false } = {}) =>
      backend.json(`/connections/${encodeURIComponent(id)}${force ? '?force=true' : ''}`, { method: 'DELETE' })
  }
}

/** What stands for a service on a row: its own mark (@kalmex/ui marks.js), else its provider's. */
const SERVICE_MARKS = { google: { mail: 'gmail', calendar: 'googlecalendar' } }
export function serviceMark(provider, key) {
  return (SERVICE_MARKS[provider] || {})[key] || provider
}

// an acting tool that still does something in an account new things do not go to: an email is answered from its own mailbox
const IN_SECOND_ACCOUNT = ['send_email']

/** What one account of a service is used for, a word or two for each live tool, by key. Never more than is true of
 *  this account under the business's settings: nothing for an account the tools do not read, no word for a tool that
 *  is off, and in an account that new things do not go to only what is still done there. The backend answers all of it
 *  (`reads`, `writes`, `modes`: the rules the tools themselves run by). */
export function abilityWords(service, item) {
  const id = String(item.id)
  if (!(service.reads || []).map(String).includes(id)) return []
  const second = service.writes != null && String(service.writes) !== id
  return (service.tools || []).map((tool) => {
    const mode = (service.modes || {})[tool]
    if (mode === 'off') return ''
    if (mode && second) return IN_SECOND_ACCOUNT.includes(tool) ? `ws.conn.toolSecond.${tool}` : ''
    return mode === 'auto' ? `ws.conn.toolAuto.${tool}` : `ws.conn.tool.${tool}`
  }).filter(Boolean)
}

/** What a service's line in an opened row says, by key. Lost access is named in two words (the row has its Reconnect);
 *  a problem by its state (the row gives its reason in full, as signing in again does not help). */
export function serviceWords(service, item, owner) {
  if (item.status !== 'connected') return [LOST_ACCESS.includes(item.status_reason) ? `ws.conn.lost.${item.status_reason}` : `ws.conn.state.${item.status}`]
  if (service.serves === 'owner' && !owner) return ['ws.conn.ownersAsk']
  const words = abilityWords(service, item)
  return words.length ? words : ['ws.conn.notRead']
}

/** What a Connect of another account of the provider asks for: every listed service's own asks, once. */
export function providerAsks(provider) {
  return [...new Set((provider.services || []).flatMap((s) => s.asks || [s.key]))]
}

/** One connection as a service row shows it: the state and reason the backend recorded for that service
 *  (`service_states`, from the service's own permissions: S10 - GOOGLE-SCOPES-MERGE), so one service that needs
 *  reconnecting never shows the account's other services as needing it, nor the reverse. */
export function asService(item, key) {
  const own = (item.service_states || {})[key]
  return own ? { ...item, status: own.status, status_reason: own.reason || null } : item
}

/** The rows of one provider in the Connections window. `accounts`: each connection once, with the listed services it
 *  holds (each in its own state) and, for the row, the state that needs the person most: lost access, then a problem.
 *  An account that holds no listed service is still a row, so that it can be disconnected. `open`: the listed services
 *  no account holds, to connect. `connected`: whether any connection of the provider exists. */
export function accountRows(provider, connections) {
  const mine = (connections || []).filter((c) => c && c.provider === provider.provider)
  const listed = provider.services || []
  const accounts = mine.map((c) => {
    const services = listed.filter((s) => (c.services || []).includes(s.key)).map((service) => ({ service, item: asService(c, service.key) }))
    const own = services.map((s) => s.item)
    const shown = own.find((i) => i.status === 'needs_reconnect') || own.find((i) => i.status !== 'connected') || own[0] || c
    return { item: { ...c, status: shown.status, status_reason: shown.status_reason || null }, services }
  })
  return { accounts, connected: mine.length > 0,
    open: listed.filter((s) => !accounts.some((a) => a.services.some((h) => h.service.key === s.key))) }
}

/** The provider's answer in the return page's fragment: { state, code, error } (only these keys). */
export function readReturn(hash) {
  const params = new URLSearchParams(String(hash || '').replace(/^#/, ''))
  const out = {}
  for (const key of ['state', 'code', 'error']) {
    const v = params.get(key)
    if (v) out[key] = v
  }
  return out
}

/** The business a sign-in was started in (the first part of its state; not a secret). */
export function businessOfState(state) {
  const m = /^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\./.exec(String(state || ''))
  return m ? m[1] : ''
}

/** The kit chip of a connection's state: connected done, needs reconnecting needs, a problem failed. */
export function stateChip(status) {
  return status === 'connected' ? 'done' : status === 'needs_reconnect' ? 'needs' : status === 'error' ? 'failed' : 'info'
}

// The backend's reason codes (backend/services/connectors/base.py). Lost access: only signing in again fixes
// it, so Reconnect shows. Problems: a rate limit, the provider's API switched off for Kalmex's app, an
// administrator's policy, the provider not answering: reconnecting does not help, so Reconnect never shows.
export const LOST_ACCESS = ['revoked_or_expired', 'scope_missing', 'unauthorized', 'no_token']
export const PROBLEMS = ['provider_unavailable', 'rate_limited', 'api_disabled', 'blocked_by_admin', 'app_refused',
  'provider_refused', 'storage_unavailable']
export const REASONS = [...LOST_ACCESS, ...PROBLEMS]

/** True for a reason code the backend sends for a connection that needs attention. */
export function isReason(reason) {
  return REASONS.includes(reason)
}

/** Why a connection needs attention, in the person's language: the shared selection's line for its reason code
 *  (connection codes first, as some codes are shared with other APIs), else the generic failed line. */
export function reasonRefusal(t, reason) {
  return refusalOf(t, { code: reason }, 'ws.conn.notice.failed', { source: 'connection' })
}

/** Reconnect is offered only for lost access: a connection that needs reconnecting. */
export function offersReconnect(item) {
  return !!item && item.status === 'needs_reconnect'
}

/** The chat's notices that get a Reconnect button: lost access only (kind needs_reconnect), once per connection. */
export function reconnectNotices(notices) {
  const seen = new Set()
  return (notices || []).filter((n) => n && n.kind === 'needs_reconnect' && n.connection_id && !seen.has(n.connection_id)
    && seen.add(n.connection_id))
}

// what the return page tells the Connections window, which opens after it. The notice keeps a code, never the
// rendered sentence: the window may open later in another language, and says it in the language shown then.
export const NOTICE_KEY = 'kalmex.connections.notice'
// the return page's own codes: no answer came back, or the sign-in belongs to a business not open here
export const RETURN_CODES = ['return_no_answer', 'return_other_business']
// why finishing a sign-in failed: the backend's error codes (backend/routers/connections.py, services/connectors/flow.py).
// Only the code is kept and each has its own sentence; the backend's text is never kept or shown (English only, and
// for a server set-up problem its raw words). An unknown code says the generic failed sentence.
export const FAILURE_CODES = ['expired', 'state', 'other_business', 'other_account', 'account_taken', 'own_app_refused', 'label', 'gone', 'not_found', 'not_configured',
  'unknown_provider', 'needs_role', 'coming_soon']

/** True for a failure code Kalmex has a sentence for. */
export function knownFailure(code) {
  return [...FAILURE_CODES, ...REASONS, ...RETURN_CODES].includes(code) && !!refusalKey(code, 'connection')
}

export function keepNotice(notice) {
  const n = notice || {}
  const kept = { kind: n.kind || 'failed' }
  if (knownFailure(n.code)) kept.code = n.code
  if (n.label) kept.label = String(n.label)
  try { sessionStorage.setItem(NOTICE_KEY, JSON.stringify(kept)) } catch { /* blocked storage: the window still loads */ }
}

/** The notice's sentence in the language shown now (t is the current translate function); a failed one is a
 *  refusal (noticeRefusal). */
export function noticeText(t, notice) {
  if (!notice || notice.kind === 'failed') return ''
  if (notice.kind === 'connected') return t('ws.conn.notice.connected', { label: notice.label })
  if (notice.kind === 'partly') return t('ws.conn.notice.partly', { label: notice.label })
  if (notice.kind === 'cancelled') return t('ws.conn.notice.cancelled')
  return ''
}

/** A failed notice, as a refusal: the line of its code, else the generic failed line. */
export function noticeRefusal(t, notice) {
  return notice && notice.kind === 'failed' ? refusalOf(t, notice, 'ws.conn.notice.failed', { source: 'connection' }) : null
}


export function takeNotice() {
  try {
    const raw = sessionStorage.getItem(NOTICE_KEY)
    sessionStorage.removeItem(NOTICE_KEY)
    return raw ? JSON.parse(raw) : null
  } catch { return null }
}
