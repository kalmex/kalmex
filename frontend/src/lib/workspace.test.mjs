// The active-business store: remembered per signed-in person, never inherited by another person,
// and still working in memory when the browser refuses storage.
import {
  chooseWorkspace, clearWorkspace, getWorkspace, getWorkspaceId, getWorkspaces, rememberedWorkspace,
  resetWorkspaceStore, scopedKey, setWorkspace, setWorkspacePerson, setWorkspaces, subscribeWorkspace, workspaceStorageKey,
} from './workspace.js?workspace-test'

const originalStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')

let failed = 0
const check = (label, condition) => {
  if (condition) console.log('PASS ' + label)
  else { failed += 1; console.log('FAIL ' + label) }
}

function memoryStorage() {
  const map = new Map()
  return { map, getItem: k => (map.has(k) ? map.get(k) : null), setItem: (k, v) => map.set(k, String(v)), removeItem: k => map.delete(k) }
}

const A = { id: 'ws-a', name: 'Padel Club', role: 'owner' }
const B = { id: 'ws-b', name: 'Corner Bakery', role: 'member' }

// ── remembered per person ──
{
  resetWorkspaceStore()
  const store = memoryStorage()
  globalThis.localStorage = store
  setWorkspacePerson('person-1')
  check('a person with nothing remembered starts with no business', getWorkspace() === null)
  setWorkspace({ ...A, member_count: 3 })
  check('the active business is readable', getWorkspaceId() === 'ws-a' && getWorkspace().name === 'Padel Club')
  check('only id, name and role are kept', JSON.stringify(Object.keys(getWorkspace())) === '["id","name","role"]')
  check('it is remembered under the person', JSON.parse(store.getItem(workspaceStorageKey('person-1'))).id === 'ws-a')

  setWorkspacePerson('person-2')
  check('a second person never inherits the first person\'s business', getWorkspace() === null)
  setWorkspace(B)
  check('the second person has their own choice', rememberedWorkspace('person-2').id === 'ws-b')
  check('...and the first person\'s choice is untouched', rememberedWorkspace('person-1').id === 'ws-a')

  setWorkspacePerson('person-1')
  check('signing back in restores that person\'s business', getWorkspaceId() === 'ws-a')

  setWorkspacePerson(null)
  check('signing out forgets the business in memory', getWorkspace() === null)
  check('...but keeps the remembered choice for next time', rememberedWorkspace('person-1').id === 'ws-a')

  setWorkspacePerson('person-1')
  clearWorkspace()
  check('clearing forgets the remembered business', getWorkspace() === null && rememberedWorkspace('person-1') === null)
}

// ── listeners ──
{
  resetWorkspaceStore()
  globalThis.localStorage = memoryStorage()
  setWorkspacePerson('person-1')
  const seen = []
  const stop = subscribeWorkspace(state => seen.push(state.active?.id || null))
  setWorkspace(A)
  setWorkspace(B)
  stop()
  setWorkspace(A)
  check('subscribers hear every change until they unsubscribe', JSON.stringify(seen) === '["ws-a","ws-b"]')
  subscribeWorkspace(() => { throw new Error('broken listener') })
  let fine = true
  try { setWorkspace(B) } catch { fine = false }
  check('a failing listener does not break the store', fine && getWorkspaceId() === 'ws-b')
}

// ── the list keeps the active name and role current ──
{
  resetWorkspaceStore()
  globalThis.localStorage = memoryStorage()
  setWorkspacePerson('person-1')
  setWorkspace(A)
  setWorkspaces([{ ...A, name: 'Padel Club North', role: 'admin', last_used_at: '2026-10-01' }, B])
  check('the business list is kept', getWorkspaces().length === 2)
  check('a rename or role change reaches the active business', getWorkspace().name === 'Padel Club North' && getWorkspace().role === 'admin')
  check('...and the remembered copy', rememberedWorkspace('person-1').name === 'Padel Club North')
}

// ── storage that throws (private windows, blocked site data) ──
{
  resetWorkspaceStore()
  globalThis.localStorage = {
    getItem() { throw new Error('denied') }, setItem() { throw new Error('denied') }, removeItem() { throw new Error('denied') },
  }
  let ok = true
  try {
    setWorkspacePerson('person-1')
    setWorkspace(A)
    clearWorkspace()
    setWorkspace(B)
  } catch { ok = false }
  check('a refusing storage never throws', ok)
  check('...and the choice still holds in memory', getWorkspaceId() === 'ws-b')
  check('...and nothing is reported as remembered', rememberedWorkspace('person-1') === null)

  resetWorkspaceStore()
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('SecurityError') } })
  ok = true
  try { setWorkspacePerson('person-1'); setWorkspace(A) } catch { ok = false }
  check('even reading localStorage itself may throw', ok && getWorkspaceId() === 'ws-a')
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, writable: true, value: memoryStorage() })

  resetWorkspaceStore()
  globalThis.localStorage = memoryStorage()
  globalThis.localStorage.setItem(workspaceStorageKey('person-1'), '{not json')
  setWorkspacePerson('person-1')
  check('a damaged stored value is ignored', getWorkspace() === null)
}

// ── saved screen data is kept per business ──
{
  resetWorkspaceStore()
  globalThis.localStorage = memoryStorage()
  check('without a business, keys are unchanged', scopedKey('kalmex_swr_tasks') === 'kalmex_swr_tasks')
  setWorkspacePerson('person-1')
  setWorkspace(A)
  const inA = scopedKey('kalmex_swr_tasks')
  setWorkspace(B)
  check('each business gets its own storage key', inA !== scopedKey('kalmex_swr_tasks') && inA.includes('ws-a'))
}

// ── which business opens ──
{
  const list = [
    { id: 'ws-a', name: 'Padel Club', role: 'owner', last_used_at: '2026-10-01T10:00:00Z' },
    { id: 'ws-b', name: 'Corner Bakery', role: 'member', last_used_at: '2026-10-20T10:00:00Z' },
  ]
  check('the remembered business wins while the person belongs to it',
    chooseWorkspace({ remembered: { id: 'ws-a' }, workspaces: list, active: { id: 'ws-b' } }).id === 'ws-a')
  check('a remembered business the person left falls back to the server\'s active one',
    chooseWorkspace({ remembered: { id: 'gone' }, workspaces: list, active: { id: 'ws-a' } }).id === 'ws-a')
  check('without either, the most recently used one opens',
    chooseWorkspace({ remembered: null, workspaces: list, active: null }).id === 'ws-b')
  check('no business at all means onboarding', chooseWorkspace({ remembered: { id: 'ws-a' }, workspaces: [], active: null }) === null)
}

if (originalStorage) Object.defineProperty(globalThis, 'localStorage', originalStorage)
else delete globalThis.localStorage
console.log(failed ? `\n${failed} failed` : '\nall passed')
if (failed) throw new Error(`${failed} checks failed`)
