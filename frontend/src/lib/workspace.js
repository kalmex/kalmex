// The active business ("workspace") of this browser tab - ONE small store, no React, no Supabase.
//
// One person can belong to several businesses with one login. Every backend call names the business
// it acts on (the X-Kalmex-Workspace header, or the kalmex.workspace.* WebSocket subprotocol), so the
// choice lives here and api.js reads it on every request.
//
// The choice is remembered per signed-in person in localStorage (kalmex_workspace:<person id>), so a
// second person signing in on the same browser never inherits the first person's business. Every
// storage access is wrapped: private windows and blocked storage throw, and the store must keep
// working in memory when they do. Other tabs keep their own in-memory choice until they reload, so a
// switch in one tab never changes the business another tab is showing.

const KEY_PREFIX = 'kalmex_workspace:'

let state = { personId: null, active: null, list: [] }
const listeners = new Set()

function storage() {
  try { return globalThis.localStorage || null } catch { return null }
}

function clean(ws) {
  if (!ws || typeof ws !== 'object' || typeof ws.id !== 'string' || !ws.id) return null
  return { id: ws.id, name: typeof ws.name === 'string' ? ws.name : '', role: typeof ws.role === 'string' ? ws.role : '' }
}

export function workspaceStorageKey(personId) {
  return KEY_PREFIX + personId
}

export function rememberedWorkspace(personId) {
  if (!personId) return null
  try {
    const raw = storage()?.getItem(workspaceStorageKey(personId))
    return raw ? clean(JSON.parse(raw)) : null
  } catch { return null }
}

function remember(personId, ws) {
  if (!personId) return
  try {
    const s = storage()
    if (!s) return
    if (ws) s.setItem(workspaceStorageKey(personId), JSON.stringify(ws))
    else s.removeItem(workspaceStorageKey(personId))
  } catch { /* storage blocked or full: the in-memory choice still holds for this tab */ }
}

function emit() {
  for (const fn of [...listeners]) { try { fn(state) } catch { /* a listener failing must not stop the others */ } }
}

export function getWorkspaceState() { return state }
export function getWorkspace() { return state.active }
export function getWorkspaceId() { return state.active?.id || null }
export function getWorkspacePerson() { return state.personId }
export function getWorkspaces() { return state.list }

// The signed-in person changed (sign-in, sign-out, another account). Loads that person's remembered
// business; a different person never sees the previous one's choice.
export function setWorkspacePerson(personId) {
  const id = personId || null
  if (id === state.personId) return
  state = { personId: id, active: id ? rememberedWorkspace(id) : null, list: [] }
  emit()
}

export function setWorkspace(ws) {
  const active = clean(ws)
  state = { ...state, active }
  remember(state.personId, active)
  emit()
}

/** Signed out: this browser still opens the same business next time, by its id; its name is not left behind. */
export function forgetBusinessNames(store = storage()) {
  try {
    const keys = Array.from({ length: store?.length || 0 }, (_, i) => store.key(i)).filter((key) => key?.startsWith(KEY_PREFIX))
    for (const key of keys) {
      const kept = clean(JSON.parse(store.getItem(key)))
      if (kept) store.setItem(key, JSON.stringify({ id: kept.id }))
      else store.removeItem(key)
    }
  } catch { /* storage blocked: nothing is kept there */ }
}

export function clearWorkspace() { setWorkspace(null) }

export function setWorkspaces(list) {
  const next = Array.isArray(list) ? list.map(w => ({ ...w, id: String(w?.id || '') })).filter(w => w.id) : []
  state = { ...state, list: next }
  // Keep the active entry's name and role current (a rename, a role change).
  if (state.active) {
    const fresh = next.find(w => w.id === state.active.id)
    if (fresh && (fresh.name !== state.active.name || fresh.role !== state.active.role)) {
      const active = clean(fresh)
      state = { ...state, active }
      remember(state.personId, active)
    }
  }
  emit()
}

// A browser-storage key for data that belongs to the active business (cached screens, the open
// chat, drafts), so a switch never shows one business's saved data under another's name.
export function scopedKey(key) {
  const id = state.active?.id
  return id ? `${key}@${id}` : key
}

export function subscribeWorkspace(fn) {
  listeners.add(fn)
  return () => { listeners.delete(fn) }
}

// Which business to open, given what this browser remembers and what the account reports.
// The remembered one wins while the person still belongs to it; then the server's active (most
// recently used); then the most recently used in the list; then the first.
export function chooseWorkspace({ remembered, workspaces, active } = {}) {
  const list = Array.isArray(workspaces) ? workspaces.filter(w => w && w.id) : []
  if (!list.length) return null
  const byId = id => list.find(w => String(w.id) === String(id))
  const pick = (remembered && byId(remembered.id)) || (active && byId(active.id))
    || [...list].sort((a, b) => String(b.last_used_at || '').localeCompare(String(a.last_used_at || '')))[0]
  return clean({ ...pick, id: String(pick.id) })
}

// Tests only: forget everything held in memory.
export function resetWorkspaceStore() {
  state = { personId: null, active: null, list: [] }
  listeners.clear()
}
