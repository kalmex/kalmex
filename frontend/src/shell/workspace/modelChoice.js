// The words and order of the two model screens: the quick select in the chat composer (hud/chat2/QuickSelect.jsx)
// and the full menu in Settings, AI models
// (ModelsWindow.jsx). Both read one view, GET /models (backend services/ai/model_view.py), and write only through the
// routes of routers/models.py; nothing here decides which model runs or what a warning says, it only words the
// codes and figures the backend computed (catalog.warnings). Numbers and money go through the app's format layer.
import { formatDate, formatMoneyByKind } from '../../lib/format.js'

export const CURRENCY = 'USD'           // providers bill in US dollars (backend services/locale_defaults.py)
// each warning code of catalog.warnings and the name of its line (models.warn.<name>; the cheaper note is its own line)
const WARN = { dearer: 'dearer', dearer_job: 'dearerJob', slower: 'slower', slower_job: 'slowerJob',
  heavy_for_replies: 'heavyForReplies', light_for_jobs: 'lightForJobs', not_tested: 'notTested', reliability: 'reliability',
  retiring: 'retiring', switch_cache: 'switchCache', price_change: 'priceChange' }
const WHY = ['cannot_do', 'no_key', 'retired', 'not_listed', 'unpriced', 'not_answering', 'not_allowed', 'cannot_run']

const rate = (amount) => formatMoneyByKind('rate', amount, CURRENCY)
const ratio = (value) => String(Math.round(Number(value) * 10) / 10)

/** The kind of work as a name ("Replies") and inside a sentence ("replies"). */
export const kindName = (t, kind) => t(`models.kind.${kind}`)
export const kindWord = (t, kind) => t(`models.kindWord.${kind}`)

export function rowOf(view, id) {
  return ((view && view.models) || []).find((m) => m.id === id) || null
}

/** The name people read for a model: its catalogue label; a model the catalogue does not name keeps its id. */
export function labelOf(view, id) {
  const row = rowOf(view, id)
  return (row && row.label) || String(id || '')
}

export function providerName(view, provider) {
  const p = ((view && view.providers) || []).find((x) => x.provider === provider)
  return (p && p.name) || provider
}

// Offer only defaults the runtime honours and this person can set.
export function windowKinds(view) {
  return (view?.kinds || []).filter(k => k.honoured && (k.levels?.includes('person') ||
    (view.manages && k.levels?.includes('business'))))
}

export function kindOf(view, kind) {
  return ((view && view.kinds) || []).find((k) => k.kind === kind) || null
}

/** The lines under a choice: each warning (and the cheaper note) of the backend, in its order, worded. The
 *  `level`'s reference names the model the figures are compared with. */
export function warningLines(t, view, kind, model, level) {
  const k = kindOf(view, kind)
  const row = k && k.rows && k.rows[model]
  const list = (row && row.warnings && row.warnings[level]) || []
  const ref = labelOf(view, k && k.reference && k.reference[level])
  const next = labelOf(view, k && k.recommended)
  const job = k && k.quick === 'heavy'
  return list.filter((w) => WARN[w.code] || w.code === 'cheaper').map((w) => {
    const [cost, refCost] = [rate(w.cost), rate(w.ref_cost)]
    const vars = { ratio: w.ratio != null ? ratio(w.ratio) : '', cost, refCost, ref, kind: kindWord(t, kind), right: w.right, total: w.total,
      date: w.date ? formatDate(w.date) : '', provider: providerName(view, (rowOf(view, model) || {}).provider), next }
    const name = w.code === 'price_change' && (w.unit === 'job' || job) ? 'priceChangeJob' : WARN[w.code]
    const text = w.code === 'cheaper' ? t('models.note.cheaper', vars) : t(`models.warn.${name}`, vars)
    return { code: w.code, level: w.level, text }
  })
}

/** What one unit of the kind costs on the model: "about $0.0035 a reply" (a measured mix), else its prices per
 *  million tokens; nothing when the catalogue has no price. */
export function costText(t, view, kind, model) {
  const row = rowOf(view, model)
  if (!row) return ''
  const k = kindOf(view, kind)
  // what this business's own finished calls cost: the median of a whole call (never the catalogue's mix for it)
  if (row.measured && row.measured.status === 'measured') {
    return t('models.cost.measured', { cost: rate(row.measured.median_usd), calls: row.measured.calls })
  }
  const usd = row.cost && row.cost[kind]
  if (usd != null) {
    const vars = { cost: rate(usd) }
    return k && k.quick === 'heavy' ? t('models.cost.job', vars) : t('models.cost.reply', vars)
  }
  if (row.prices && row.prices.input != null) {
    return t('models.cost.perMillion', { input: rate(row.prices.input), output: rate(row.prices.output) })
  }
  return row.measured ? t('models.measured.none') : ''
}

/** Its speed: the median seconds of a whole call this business measured, else the catalogue's speed for the kind, or nothing (never an invented figure). */
export function speedText(t, view, kind, model) {
  const m = (rowOf(view, model) || {}).measured
  if (m?.status === 'measured' && m.median_seconds != null) return t('models.speed.measured', { s: ratio(m.median_seconds) })
  const s = ((rowOf(view, model) || {}).speed || {})[kind]
  const first = s && s.first_word_ms && s.first_word_ms.median
  if (first) return t('models.speed.start', { s: ratio(first / 1000) })
  if (s && s.output_tokens_per_second) return t('models.speed.writes', { n: Math.round(s.output_tokens_per_second) })
  return ''
}

export function contextText(t, row) {
  if (!row || !row.context_tokens) return ''
  if (row.context_tokens >= 1000000) return t('models.context.millions', { n: ratio(row.context_tokens / 1000000) })
  return t('models.context.size', { n: Math.round(row.context_tokens / 1000) })
}

/** Why a model cannot be chosen at this level now (null: it can), in a short word for its row. */
export function whyText(t, view, kind, model, level) {
  const k = kindOf(view, kind)
  const row = k && k.rows && k.rows[model]
  if (!row) return t('models.why.cannot_do')
  const code = row.why || (row.refused && row.refused[level]) || null
  if (!code) return null
  return t(`models.why.${WHY.includes(code) ? code : 'cannot_run'}`)
}

/** The empty option of a level's Choice: the model that runs without this level's own choice, from the view's
 *  reference (the same resolve the request makes, GET /models), named by where it comes from: the business default
 *  when that is what runs, else Kalmex's recommendation.*/
export function fallbackLabel(t, view, kind, level) {
  const k = kindOf(view, kind)
  const model = k && k.reference ? k.reference[level] : null
  if (!model) return t('models.menu.kalmexNone')
  const vars = { model: labelOf(view, model) }
  // web search and background work go with the replies' model until somebody picks another one (selection.FOLLOWS)
  if (k.follows && !(level !== 'business' && k.values?.business)) return k.follows.can ? t('models.menu.sameAsReplies', vars)
    : t('models.menu.repliesCannot', { ...vars, replies: labelOf(view, k.follows.model) })
  if (level !== 'business' && k.values && k.values.business === model) return t('models.menu.businessPick', vars)
  return t('models.menu.kalmexPick', vars)
}

/** The models this person may save at the level for the kind (the write route's own check, done by the backend). */
export function choosable(view, kind, level) {
  const k = kindOf(view, kind)
  if (!k || !(k.levels || []).includes(level)) return []
  return Object.entries(k.rows || {}).filter(([, r]) => !r.why && r.refused && r.refused[level] == null).map(([m]) => m)
}

/** The quick select's sections: each kind a reader honours with a quick class and its fitting, ready, allowed models. */
export function quickSections(view) {
  return ((view && view.kinds) || []).filter((k) => k.honoured && k.quick && (k.levels || []).includes('chat'))
    .map((k) => ({ kind: k.kind, quick: k.quick, models: k.quick_models || [], current: k.resolved && k.resolved.model,
      skipped: !!skippedOf(k), personal: k.values?.person, own: !!k.values?.chat && k.values.chat !== k.values.person, fallback: k.reference && k.reference.chat }))
}

// the first choice of the order (this chat's, the person's, the business's) that can not be used now
const skippedOf = (k) => (k?.resolved?.dropped || []).find((d) => ['chat', 'person', 'business'].includes(d.layer) && d.model !== k.resolved.model && !d.model.startsWith('local:'))

/** The chosen reply model can not be used and another one answers: { chosen, business, why, model, level, can }, else null.
 *  `level`: where the model that answers is saved to become the choice: this chat's own pick when it has one, else the
 *  person's default. `can`: whether this person may save it. */
export function insteadOf(view) {
  const k = kindOf(view, 'conversation')
  const first = k?.resolved?.model ? skippedOf(k) : null
  if (!first) return null
  const { model } = k.resolved
  const level = k.values?.chat ? 'chat' : 'person'
  const row = k.rows?.[model]
  return { chosen: first.model, business: first.layer === 'business', why: first.reason, model, level,
    can: !!row && (k.levels || []).includes(level) && row.refused?.[level] == null }
}

const DATED = /-\d{4}-?\d{2}-?\d{2}$/
const versionOf = (id) => (String(id).replace(DATED, '').match(/\d+/g) || []).map(Number)
const byVersion = (a, b) => {
  const x = versionOf(a), y = versionOf(b)
  for (let i = 0; i < Math.max(x.length, y.length); i++) { const d = (y[i] || 0) - (x[i] || 0); if (d) return d }
  return 0
}

/** One provider's models, newest first: by the provider's own date where it gives one for all of them, else by the numbers
 *  in the name (Google gives no dates). A dated copy ("gpt-4.1-2025-04-14") of a model that is listed too is the same model
 *  and is left out, unless it is the one in use. */
export function newestFirst(models, using = null) {
  const ids = new Set(models.map((m) => m.id))
  const own = models.filter((m) => m.id === using || !DATED.test(m.id) || !ids.has(String(m.id).replace(DATED, '')))
  const dated = own.every((m) => m.released)
  return [...own].sort((a, b) => (dated ? Date.parse(b.released) - Date.parse(a.released) : 0) || byVersion(a.id, b.id) || String(a.name).localeCompare(String(b.name)))
}

// Public catalogue facts stay visible even when this key's live list is shorter.
// A discovered id can add a row, never a price or permission to use it.
export function providerRows(setting, live, provider, using) {
  const rows = new Map(setting.models.filter(m => m.provider === provider).map(m => [m.id, m]))
  for (const m of live || []) {
    if (m.provider !== provider) continue
    const known = rows.get(m.id)
    rows.set(m.id, { ...known, id: m.id, label: known?.label || m.name || m.id,
      state: m.state, released: m.released, retires_on: m.retires_on, unknown: !known })
  }
  const current = [], older = []
  for (const m of newestFirst([...rows.values()], using)) {
    const retired = m.status === 'retired' || m.state === 'retired'
    const visible = !retired && (m.status === 'current' || m.unknown)
    const group = visible ? current : older
    group.push({ ...m, retired })
  }
  current.sort((a, b) => (a.prices?.input ?? Infinity) - (b.prices?.input ?? Infinity))
  return { current, older }
}

/** The mover's notices, worded: a setting cleared because its provider retired
 *  the model, with the model that does the kind now (the backend's resolve), or that none can yet; Kalmex's own pick
 *  moved the same way. `here`: the quick select shows only this chat's pick of the chat notices. Each: { id (null:
 *  Kalmex's pick, nothing to close), level, kind, text }. */
export function movedLines(t, view, { here = false } = {}) {
  return ((view && view.moved) || []).filter((m) => !here || m.level !== 'chat' || m.here).map((m) => {
    const values = { old: m.label || String(m.model || ''), provider: providerName(view, m.provider),
      kind: kindWord(t, m.kind), new: m.now ? labelOf(view, m.now) : '' }
    const text = !m.now ? t('models.line.retiredGone', values)
      : m.level === 'business' ? t('models.line.retiredMovedBusiness', values) : t('models.line.retiredMoved', values)
    return { id: m.id || null, level: m.level, kind: m.kind, text }
  })
}

/** The reply model a request runs on now (what the button and the HUD's quiet line name), from the view. */
export function replyModel(view) {
  const k = kindOf(view, 'conversation')
  return k && k.resolved ? k.resolved.model : null
}

/** The person's own model when it is the one that answers (`ai`: GET /ai/state). */
export const ownModel = (view, ai) => {
  const own = ai && ai.local && ai.local.model && String(ai.local.model).replace(/^local:/, '')
  // a chat with a pick keeps it, the own model like any other; without one the person's last choice counts (selection.py, local_models.py)
  const here = kindOf(view, 'conversation')?.values?.chat
  return own && (here ? here.startsWith('local:') : ai.local.mode === 'full') ? own : null
}

/** The button's words: the chosen reply model, or the person's own (ownModel), `instead` when another one answers now, and the screen reader's line naming
 *  every honoured kind. */
export function buttonWords(t, view, ai = null) {
  const reply = replyModel(view), own = ownModel(view, ai)
  if (own) return { text: own, aria: t('models.quick.ariaReplies', { model: own }) }
  if (!view) return { text: t('models.quick.loading'), aria: t('models.quick.loading') }
  const other = insteadOf(view)
  if (other) {
    const chosen = labelOf(view, other.chosen), model = labelOf(view, reply)
    return { text: chosen, instead: t('models.quick.answersNow', { model }), aria: t('models.quick.ariaInstead', { chosen, model }) }
  }
  const text = reply ? labelOf(view, reply) : t('models.quick.none')
  const jobs = kindOf(view, 'jobs')
  const aria = jobs && jobs.honoured && jobs.resolved && jobs.resolved.model
    ? t('models.quick.aria', { model: text, jobModel: labelOf(view, jobs.resolved.model) })
    : t('models.quick.ariaReplies', { model: text })
  return { text, aria }
}

/** The words under the orb on the main screen: the model that answers a new chat, of any provider or this computer; with no
 *  usable AI the words of the model button ("No AI yet"). `ai` is the one state (GET /ai/state), `view` the one setting. */
export function orbModelWords(t, view, ai) {
  if (ai && ai.state === 'no_key') return t('hud.ai.chat.noAi')
  const model = ownModel(view, ai) ? null : replyModel(view)
  return model ? labelOf(view, model) : buttonWords(t, view, ai).text
}

// ------------------------------------------------------------------ the AI models window

/** What answers this person's chat now, from the one state and the one setting: { model, where } or null. */
export function answeringNow(setting, ai, local) {
  const k = kindOf(setting, 'conversation')
  const cloud = k && k.resolved && k.resolved.model ? k.resolved.model : null
  const name = local && local.state && local.state.saved ? local.state.name || local.state.model : ''
  if (name && ai && ai.local && ai.local.mode === 'full') return { model: name, where: 'local' }
  if (cloud && (!ai || ai.state === 'works' || ai.state === 'not_tried')) return { model: labelOf(setting, cloud), where: 'cloud' }
  return null
}

/** The state of a provider's row: from the one state of the business, else from the provider list. */
export function providerWord(ai, provider, info) {
  const row = ai && (ai.providers || []).find((r) => r.provider === provider)
  if (row) return { works: 'ready', key_rejected: 'rejected', no_credit: 'noCredit' }[row.state] || 'ready'
  return info && info.connected ? 'ready' : 'noKey'
}

/** The row's state in one word of the window's list: `ready` (it answers or models were found), `notRunning` (nothing
 *  found yet: it keeps looking), `empty` (a server answers with no model), `wantsKey` (it answers only with its key),
 *  `notInUse` (the role no longer allows it); null
 *  when it is not offered here (a hosted Kalmex). */
export function localRow(L) {
  const s = L.state
  if (!s || s.self_hosted === false) return null
  if (s.saved && s.allowed === false) return { word: 'notInUse', button: 'open' }
  if (L.found && L.found.state === 'found') return L.found.count ? { word: 'ready', button: 'open' } : { word: 'empty', button: 'open' }
  if (L.found && L.found.state === 'key') return { word: 'wantsKey', button: 'open' }
  if (s.saved && !L.found) return { word: 'ready', button: 'open' }          // still looking: what was saved stays
  return { word: 'notRunning', button: 'look' }
}

