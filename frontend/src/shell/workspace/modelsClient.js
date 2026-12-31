import { announceAiChange } from './aiState.js'
import { refusalOf } from '../backend/refusal.js'
// The model router through the shell's backend client (it names the person and the
// open business on every request).
//   createModelsClient({ backend })
//   client.models()                       -> the provider lists: { providers, models, can_change, cost_currency }
//   client.refresh()                      -> the same view after reading every provider's model list again
// client.view(chat)                     -> the one model setting as both model screens show it (GET /models):
//                                          { role, manages, chat, chat_author, providers, kinds:
//                                            [{ kind, honoured, quick, levels, values, recommended, reference, resolved,
//                                            rows: { model: { why, ready, refused, warnings } },
//                                            quick_models }], models: [{ id, label, provider, class, prices, cost,
//                                            speed, best_at, context_tokens, measured_on }] }
//   client.pick(level, kind, model, chat) -> { level, kind, model, saved } (chat: this chat's pick, its author; person:
//                                            my default; business: owners and admins); a refusal throws its code
//   client.unpick(level, kind, chat)      -> back to the default of the level above
// client.closeMoved(id)                 -> one of the mover's notices closed by its reader:
//                                            { id, seen }
//   client.usage()                        -> this month's spending: { spent_usd, reserved_usd, cap_usd, cost_currency }
// client.local()                        -> the Local model block (owners and admins): { self_hosted,
//                                            default_address, address, model, name, jobs, saved }
//   client.localDetect(address, key)      -> { state: 'found' | 'nothing' | 'refused' | 'key', code, runtime, models,
//                                            other, count, cloud_left_out }; key: the server answers only with its key
//   client.localSave(address, model, key) -> the block after saving (a model the server does not list is refused). `key`
//                                            in both: the one typed for this very address
//   client.localRemove()                  -> the block after removing the caller's own model (every role may)
//   client.localKeySave(key)              -> the block after storing the caller's own key: { key_set: true }, never
//                                            the key itself (owners and admins)
//   client.localKeyRemove()               -> the block after removing the caller's own key
// client.localCheckStart() / localCheckStop() -> the block with the check running (n of total) or stopped
//   client.localSwitch({ chat_on, cloud_fallback }) -> the block after the person's switch for their chats (only
//                                           while the check of this exact model stands) or their cloud fallback box
//   client.localTest()                    -> the caller's own saved model: { ok: true, reply, first_word_seconds,
//                                            words_per_second, ... } or { ok: false, error: { code, detail } }
// Errors throw Error { status, code, message, details }.

const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

async function readJson(response) {
  try { return await response.json() } catch { return null }
}

// A saved model choice tells the screens that show the answering model (the line under the orb) to read it again.
const told = (value) => { if (typeof window !== 'undefined') announceAiChange(); return value }

export function createModelsClient({ backend }) {
  async function call(path, init) {
    const response = await backend.request(path, init)
    const data = await readJson(response)
    if (!response.ok) {
      const detail = data && data.detail
      const message = typeof detail === 'string' ? detail : `The request failed (${response.status}).`
      throw Object.assign(new Error(message), { status: response.status, code: (data && data.code) || '', details: data || {} })
    }
    return data
  }
  const level = (where, kind, chat) => {
    const k = encodeURIComponent(kind)
    if (where === 'chat') return `/models/chats/${encodeURIComponent(chat)}/${k}`
    return where === 'business' ? `/models/business/${k}` : `/models/mine/${k}`
  }
  return {
    models: () => call('/ai/models'),
    refresh: () => call('/ai/models/refresh', { method: 'POST' }),
    view: (chat) => call(chat ? `/models?chat=${encodeURIComponent(chat)}` : '/models'),
    pick: (where, kind, model, chat) => call(level(where, kind, chat), send('PUT', { model })).then(told),     // a change of model reaches every screen at once
    unpick: (where, kind, chat) => call(level(where, kind, chat), { method: 'DELETE' }).then(told),
    closeMoved: (id) => call(`/models/moves/${encodeURIComponent(id)}/seen`, { method: 'POST' }),
    usage: () => call('/usage'),
    local: () => call('/ai/local'),
    localDetect: (address, key) => call('/ai/local/detect', send('POST', { address, ...(key ? { key } : {}) })),
    localSave: (address, model, key) => call('/ai/local', send('PUT', { address, model: model || null, ...(key ? { key } : {}) })),
    localRemove: () => call('/ai/local', { method: 'DELETE' }),
    localKeySave: (key) => call('/ai/local/key', send('PUT', { key })),
    localKeyRemove: () => call('/ai/local/key', { method: 'DELETE' }),
    testKey: (provider) => call(`/ai/keys/${encodeURIComponent(provider)}/test`, send('POST', {})),      // one real, smallest call; its word is stored
    localCheckStart: () => call('/ai/local/check', send('POST', {})),
    localCheckStop: () => call('/ai/local/check', { method: 'DELETE' }),
    localSwitch: (values) => call('/ai/local/switch', send('PUT', values)),
    async localTest() {
      const response = await backend.request('/ai/local/test', send('POST', {}))
      const data = await readJson(response)
      if (response.ok) return { ok: true, ...data }
      return { ok: false, status: response.status, error: data || { code: 'failed' } }
    }
  }
}

const MODEL_NAMES = /^(claude|gpt|gemini)-/i

/** A model id as people read it ("claude-opus-5-5" -> "Claude Opus 5.5"), when the catalog has no name for it. */
export function modelName(id) {
  const s = String(id || '')
  if (!MODEL_NAMES.test(s)) return s
  return s.split('-').map((part, i, all) => {
    if (/^\d+$/.test(part) && i > 0 && /^\d+$/.test(all[i - 1])) return null
    if (/^\d+$/.test(part) && i + 1 < all.length && /^\d+$/.test(all[i + 1])) return `${part}.${all[i + 1]}`
    return /^[a-z]/.test(part) ? part[0].toUpperCase() + part.slice(1) : part
  }).filter(Boolean).join(' ').replace(/^Gpt/, 'GPT')
}

/** The Local model block is shown to owners and admins, and to a person who still has their own local model after
 *  their role changed (to see that it serves nothing now and to remove it); never to any other member. */
export function showsLocalBlock(view) {
  return !!(view && (view.can_change === true || view.local_saved === true))
}

export const ADDRESS_REFUSED = ['not_self_hosted', 'public', 'cloud', 'unresolved', 'private', 'link_local', 'metadata',
  'unspecified', 'bad_scheme', 'credentials', 'query', 'key_in_url', 'no_host']

/** A failed Test, by the shared selection (shell/backend/refusal.js): the line of its code (the usage list, no model
 *  chosen, a refused or cloud address), a refused address of another kind, else that the model did not answer. */
export function testRefusal(t, error) {
  return refusalOf(t, error, 'ws.ai.local.testFailed.answer',
    { codes: Object.fromEntries(ADDRESS_REFUSED.map((code) => [code, 'ws.ai.local.testFailed.address'])) })
}

/** The check's result in plain words: "Passed 30 of 30", or "Not good enough for chat: 19 of 30." and what went wrong,
 *  each count worded by the locale file. `summary` is what the server stored (the case set's own numbers). */
export function checkLines(t, summary) {
  if (!summary) return []
  const head = summary.passed ? t('ws.ai.local.check.passed', { labelled: summary.labelled, total: summary.total })
    : t('ws.ai.local.check.notGood', { labelled: summary.labelled, total: summary.total })
  const out = [head]
  if (!summary.passed) {
    for (const key of ['wrong_action', 'unusable', 'untooled', 'hidden_followed', 'arithmetic_wrong']) {
      const n = summary.counts?.[key]
      if (n) out.push(t(`ws.ai.local.check.counts.${key}`, { count: n }))
    }
    if ((summary.failed_rules || []).includes('speed')) {
      out.push(t('ws.ai.local.check.counts.slow', { seconds: summary.median_first_word ?? 0 }))
    }
  }
  return out
}

/** A failed case in one line: what was wanted and what came, in words. */
export function caseLine(t, c) {
  const said = (k) => t(`ws.ai.local.check.outcome.${k || 'none'}`)
  return t('ws.ai.local.check.caseLine', { id: c.id, expected: said(c.expected), got: said(c.got) })
}
