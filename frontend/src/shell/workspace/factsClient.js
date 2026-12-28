// The facts of the open business (feature 3.2, S15 rebuilt on the agent runtime) through the shell's backend client
// (it names the person and the open business on every request).
//
//   createFactsClient({ backend })
//   client.list(view, offset)          -> { facts, total, next_offset, mode, can_confirm, today, cut, answer_rules }
//                                         view: all | business | mine | shared | waiting
//   client.one(id)                     -> one fact with its origin and its history (earlier values)
//   client.correct(id, { value, valid_from, valid_until }) -> the new fact (a member's correction of the owner's
//                                         value comes back waiting for confirmation)
//   client.forget(id)                  -> { forgotten, places }: hidden until restored. A refusal throws.
//   client.confirm(id)                 -> the confirmed fact (owners and admins; the backend checks)
//
// Errors throw Error { status, code, message }. Every fact carries its origin: the exact words, when, who (name and
// role) and how (in chat, in pasted text, second-hand, in this window); `corrects` says when the earlier statement it
// replaced was made (never its value).
const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

async function readJson(response) {
  try { return await response.json() } catch { return null }
}

export const VIEWS = Object.freeze(['business', 'mine', 'shared', 'waiting'])

export function createFactsClient({ backend }) {
  async function call(path, init) {
    const response = await backend.request(path, init)
    const data = await readJson(response)
    if (!response.ok) {
      const detail = data && data.detail
      const inner = detail && typeof detail === 'object' && !Array.isArray(detail) ? detail : null
      const message = typeof detail === 'string' ? detail : inner && typeof inner.detail === 'string' ? inner.detail
        : `The request failed (${response.status}).`
      throw Object.assign(new Error(message), { status: response.status, code: (inner && inner.code) || (data && data.code) || '' })
    }
    return data
  }
  const one = (id) => `/facts/${encodeURIComponent(id)}`
  return {
    list: (view = 'all', offset = 0) => call(`/facts?view=${encodeURIComponent(view)}&offset=${Number(offset) || 0}`),
    one: (id) => call(one(id)),
    copies: (id) => call(`${one(id)}?copies=true`),
    correct(id, { value, valid_from: from, valid_until: until } = {}) {
      const body = { value: String(value || '').trim() }
      if (from) body.valid_from = from
      if (until) body.valid_until = until
      return call(`${one(id)}/correct`, send('POST', body))
    },
    forget: (id) => call(`${one(id)}/forget`, { method: 'POST' }),
    preview: (id) => call(`${one(id)}?preview=true`),
    erase: (id, mark) => call(`${one(id)}/erase`, send('POST', { mark })),
    restore: (id, replace) => call(`${one(id)}/restore`, send('POST', { replace })),
    confirm: (id) => call(`${one(id)}/confirm`, { method: 'POST' })
  }
}

/** How this business keeps facts (only when asked, or every stated fact), as a sentence key, or '' when unknown. */
export function modeKey(mode) {
  return mode === 'when_asked' ? 'ws.facts.mode.whenAsked' : mode === 'automatic' ? 'ws.facts.mode.automatic' : ''
}

/** The views a person sees: "shared with the business" only for owners and admins. */
export function viewsFor(role) {
  return VIEWS.filter((v) => v !== 'shared' || role === 'owner' || role === 'admin')
}

/** The kit chip of a fact: in force (done), not yet in force (info), waiting for confirmation (needs). */
export function chipOf(fact) {
  if (fact?.status === 'forgotten') return { state: 'info', key: 'ws.facts.forgotten' }
  if (!fact || fact.status !== 'active') return { state: 'needs', key: 'ws.facts.state.no' }
  if (fact.in_force === 'later') return { state: 'info', key: 'ws.facts.state.later' }
  return { state: 'done', key: 'ws.facts.state.now' }
}

/** The dates of a fact: { key, from, until } for the sentence, or null when it simply holds. */
export function datesOf(fact) {
  const from = (fact && fact.valid_from) || '', until = (fact && fact.valid_until) || ''
  if (from && until) return { key: 'ws.facts.dates.between', from, until }
  if (from) return { key: 'ws.facts.dates.from', from, until: '' }
  if (until) return { key: 'ws.facts.dates.until', from: '', until }
  return null
}

const HOW = { chat: 'ws.facts.how.chat', pasted: 'ws.facts.how.pasted', reported: 'ws.facts.how.reported',
  screen: 'ws.facts.how.screen' }

/** Where a fact came from, in pieces a screen puts into one sentence: who, their role, how and when, and the exact
 *  words. A role or a way the screen does not know reads as a member, in chat. */
export function originOf(fact) {
  const o = (fact && fact.origin) || {}
  const by = o.by || {}
  return {
    quote: o.quote || '',
    who: by.name || '',
    role: ['owner', 'admin', 'member'].includes(by.role) ? by.role : 'member',
    howKey: HOW[o.kind] || HOW.chat,
    when: o.said_at || '',
    confirmedAt: o.confirmed_at || '',
    corrected: fact && fact.corrects ? fact.corrects.said_at || '' : ''
  }
}

const REASONS = { owner_only: 'ws.facts.reason.owner_only', outranked: 'ws.facts.reason.outranked',
  lower_source: 'ws.facts.reason.lower_source', pasted: 'ws.facts.reason.pasted', reported: 'ws.facts.reason.reported' }

/** The sentence key for why a statement is not in force. */
export function reasonKey(reason) {
  return Object.prototype.hasOwnProperty.call(REASONS, reason) ? REASONS[reason] : ''
}

/** The facts of the "shared with the business" view, one group per person, in name order. */
export function groupByPerson(facts) {
  const groups = new Map()
  for (const f of facts || []) {
    const name = f.person_name || (f.origin && f.origin.by && f.origin.by.name) || ''
    if (!groups.has(name)) groups.set(name, [])
    groups.get(name).push(f)
  }
  return [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([name, list]) => ({ name, facts: list }))
}

/** After a correction: in force now, or waiting for the owner or an admin. */
export function correctionKey(fact) {
  return fact && fact.status === 'active' ? 'ws.facts.saved' : 'ws.facts.savedWaiting'
}

