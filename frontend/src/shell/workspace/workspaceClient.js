// The business ("workspace") a person works in, from the backend. One person may
// belong to several businesses with one sign-in, each with one role: owner, admin or member. This file is
// the shell's one door to that: which business is open, opening another, making one and renaming it. The
// rules for remembering the choice (per person, per browser) are S06's: lib/workspace.js.
//
// Contract:
//   createWorkspaceClient({ backend })   backend: shell/backend/backendClient.js
//   client.load(user) -> { status: 'ready', workspace }
//                      | { status: 'onboarding' }   no business to open: the screen that asks for one
// | { status: 'two-step-setup' | 'two-step-confirm', twoStep }   feature 1.11: an owner or
//                        admin must set up two-step sign-in first, or this session must do its second step
//                      | { status: 'retrying' }                   the service returned 503, or could not check the sign-in
//                      | { status: 'error', loadError }              the backend could not be reached
//   client.create(name, region)    -> { id, name, role }   a new business (owner), in the browser's time zone
// and the region's currency; open() it next
//   client.open(target)            switch on the backend, remember it here, reload the page
//   client.rename(name)             rename the open business
//   client.delete(name)             the owner deletes the open business (its name typed as confirmation)
//   client.deleteBusiness(id, name) the owner deletes one of their businesses, open or not
//   client.deleting()               the id of the business this window is deleting right now, or ''
//   client.deleted()                -> [{ id, name, deleted_at, erase_at }] this owner's deleted businesses, restorable
//   client.restore(id)              the owner brings one back (within 30 days)
//   client.security() / signIns() / endSignIn(id) / recoveryCodes() / recover(code)   the person's own account
//
// Workspace: { id, name, role, ownerName, email, country, currency, locale, timeZone, language, createdAt, empty }
// (the business from the backend; the person's country and language from what they gave at sign-up)
import { regionFor } from './regions.js'
import { registerDevice, twoStepStatus } from '../account/accountSecurity.js'
import { chooseWorkspace, getWorkspace, rememberedWorkspace, setWorkspace, setWorkspacePerson, setWorkspaces } from '../../lib/workspace.js'
import { detectedSettings } from './settingsClient.js'

const post = (body) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
const patch = (body) => ({ method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

/** The shape screens use: the business, with the person's own details beside it. */
export function workspaceShape(business, user) {
  if (!business) return null
  const meta = (user && user.user_metadata) || {}
  const region = regionFor(meta.country)
  return {
    id: business.id,
    name: String(business.name || '').trim() || String(meta.business_name || '').trim(),
    role: business.role || '',
    ownerName: String(meta.full_name || '').trim(),
    email: (user && user.email) || '',
    country: region.country,
    currency: region.currency,
    locale: region.locale,
    timeZone: region.timeZone,
    language: meta.language || 'en',
    createdAt: (user && user.created_at) || null,
    // nothing has been made in this business yet; later builds count conversations, work and data
    empty: true
  }
}

// one creation per person at a time, even when a screen asks twice at once (React strict mode)
const creating = new Map()

export function createWorkspaceClient({ backend, reload = () => window.location.reload(), auth = null } = {}) {
  let deleting = ''
  const activePath = () => `/workspaces/${encodeURIComponent(getWorkspace()?.id || '')}`

  async function load(user) {
    const personId = user && user.id
    if (!personId) return { status: 'idle' }
    setWorkspacePerson(personId)
    // this browser names itself once per sign-in session (a new device alerts the account's owner)
    if (auth && auth.accessToken) await registerDevice(backend, await auth.accessToken())
    let account
    try {
      account = await backend.json('/account/me', { workspace: false })
    } catch (e) {
      // a sign-in that is over has signed this browser out by now (auth/authClient.js refresh): a 401 that is still
      // here means the sign-in service gave no answer
      if (e.status === 401 || e.status === 503) return { status: 'retrying' }
      // the backend is out of reach: keep working in the business this browser remembers, if any
      const remembered = rememberedWorkspace(personId)
      if (remembered) { setWorkspace(remembered); return { status: 'ready', workspace: workspaceShape(remembered, user), offline: true } }
      return { status: 'error', loadError: { code: e.code } }
    }
    // an answer without the list is a failed read, never "no business": the remembered business must not be forgotten
    // for it, or the next open shows another business
    if (!account || !Array.isArray(account.workspaces)) return { status: 'retrying' }
    const list = account.workspaces
    setWorkspaces(list)
    const second = twoStepStatus(account)
    if (second === 'confirm') return { status: 'two-step-confirm', twoStep: account.two_step }
    let chosen = chooseWorkspace({ remembered: rememberedWorkspace(personId), workspaces: list, active: account && account.active })
    // the business named at sign-up is made the first time the person comes in, once in their life: the server
    // refuses it to anyone who ever had a business, and the person then gets the screen that asks them to create one
    const named = String((user.user_metadata || {}).business_name || '').trim()
    if (!chosen && named) {
      try {
        // The browser suggests its current place; the server judges the starting settings.
        const start = detectedSettings()
        if (!creating.has(personId)) creating.set(personId, backend.json('/workspaces', { ...post({ name: named, first: true, ...start }), workspace: false }))
        const made = await creating.get(personId)
        chosen = { id: String(made.id), name: made.name || named, role: made.role || 'owner' }
        setWorkspaces([...list, chosen])
      } catch { chosen = null } finally { creating.delete(personId) }
    }
    if (!chosen) { setWorkspace(null); return { status: 'onboarding' } }
    setWorkspace(chosen)
    // two-step sign-in is asked of the business that opens (an owner or admin of a business requiring it)
    let gate = account
    if (!account.active || String(account.active.id) !== String(chosen.id)) {
      try { gate = await backend.json('/account/me') } catch { gate = account }
    }
    if (twoStepStatus(gate) === 'setup') return { status: 'two-step-setup', twoStep: gate.two_step }
    if (twoStepStatus(gate) === 'confirm') return { status: 'two-step-confirm', twoStep: gate.two_step }
    const here = String(gate?.active?.id) === String(chosen.id)
    return { status: 'ready', workspace: workspaceShape(chosen, user), ...(here && Number.isInteger(gate.live_after) && { liveAfter: gate.live_after }) }
  }

  return {
    load,
    async create(name) {
      const made = await backend.json('/workspaces', { ...post({ name: String(name).trim(), ...detectedSettings() }), workspace: false })
      return { id: String(made.id), name: made.name || String(name).trim(), role: made.role || 'owner' }
    },
    async open(target) {
      const result = await backend.json('/workspaces/switch', { ...post({ workspace_id: target.id }), workspace: false })
      setWorkspace((result && result.active) || target)
      // every screen loads the new business from scratch: one business's data never shows under another's name
      reload()
    },
    rename: (name) => backend.json(activePath(), patch({ name: String(name).trim() })),
    delete: (name) => backend.json(activePath(), { method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: String(name).trim() }) }),
    deleting: () => deleting,
    async deleteBusiness(id, name) {
      deleting = id
      try {
        return await backend.json(`/workspaces/${encodeURIComponent(id)}`, { method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: String(name).trim() }) })
      } catch (error) { deleting = ''; throw error }
    },
    deleted: async () => ((await backend.json('/workspaces/deleted', { workspace: false })) || {}).workspaces || [],
    restore: (id) => backend.json(`/workspaces/${encodeURIComponent(id)}/restore`, { ...post({}), workspace: false }),
    security: () => backend.json('/account/security'),
    signIns: async () => ((await backend.json('/account/sign-ins', { workspace: false })) || {}).sign_ins || [],
    endSignIn: (id) => backend.json(`/account/sign-ins/${encodeURIComponent(id)}`, { method: 'DELETE', workspace: false }),
    recoveryCodes: async () => ((await backend.json('/account/two-step/recovery-codes', { ...post({}), workspace: false })) || {}).codes || [],
    recover: (code) => backend.json('/account/two-step/recover', { ...post({ code: String(code).trim() }), workspace: false })
  }
}
