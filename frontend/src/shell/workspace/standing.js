// THE one place that turns "the server said no" into what this window shows. Any refused request and the closing of the
// live line say only 'refused' (backend/backendClient.js); here the server is asked once what this person may see now,
// naming the open business, and its answer decides:
//   the sign-in is over        that same request signs the whole browser out (auth/authClient.js refresh)
//   not in this business       lost(business): removed from it, or it was deleted (false: this window sees to it itself)
//   another role               role(business, role)
//   a second step is asked     secondStep()
//   nothing changed            nothing happens
//   no answer                  nothing is decided: the screen stays, and the question is asked again
import { WORKSPACE_HEADER } from '../../lib/backendRequest.js'
import { getWorkspace, setWorkspaces } from '../../lib/workspace.js'
import { twoStepStatus } from '../account/accountSecurity.js'

const AGAIN_MS = 3000

export function createStanding({ backend, lost, role, secondStep }) {
  let asking = false
  let more = false             // refused again while the question was out: ask once more after it
  let timer = null
  let stopped = false

  async function answer(open) {
    try {
      return await backend.json('/account/me', { workspace: false, quiet: true, headers: open ? { [WORKSPACE_HEADER]: open.id } : {} })
    } catch (error) {
      return open && error.status === 403 && error.code === 'not_a_member' ? 'lost' : null
    }
  }

  async function ask() {
    if (stopped) return
    if (asking) { more = true; return }
    asking = true
    clearTimeout(timer)
    const open = getWorkspace()
    const account = await answer(open)
    asking = false
    if (stopped) return
    if (more || getWorkspace()?.id !== open?.id) { more = false; ask(); return }
    if (account === 'lost') { if (lost(open) !== false) stop(); return }
    if (!Array.isArray(account?.workspaces)) { timer = setTimeout(ask, AGAIN_MS); return }
    if (!open || twoStepStatus(account)) { secondStep(); return }
    const now = account.active?.role
    setWorkspaces(account.workspaces)
    if (now && now !== open.role) role(open, now)
  }

  function stop() {
    stopped = true
    clearTimeout(timer)
  }

  return { ask, stop }
}

// A lost business is left by loading the page again, as every switch of business is; the reason waits in this tab.
const WHY = 'kalmex.access.lost'

export function keepWhy(person, name) {
  try { sessionStorage.setItem(WHY, JSON.stringify({ person, name })) } catch { /* storage blocked: the next screen opens without the line */ }
}

export function takeWhy(person) {
  try {
    const why = JSON.parse(sessionStorage.getItem(WHY))
    if (!why || !person) return null
    sessionStorage.removeItem(WHY)
    return why.person === person ? why.name : null
  } catch { return null }
}
