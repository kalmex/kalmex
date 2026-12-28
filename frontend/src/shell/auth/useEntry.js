// What a self-hosted installation tells a visitor before signing in: is sign-up open, can a reset link be mailed, and `first`: it has no
// account yet, so its first page is "Create your workspace".
// null while the answer is on its way. A hosted Kalmex is always open and always mails, so nothing is asked there.
import { useCallback, useEffect, useState } from 'react'
import { config } from '../config.js'
import { useWorkspace } from '../workspace/WorkspaceProvider.jsx'

const OPEN = Object.freeze({ signUp: true, resetMail: true })

export async function readEntry(backend) {
  try {
    const r = await backend.request('/account/entry', { workspace: false })
    if (!r.ok) return OPEN
    const body = await r.json()
    return { signUp: body.sign_up !== false, resetMail: body.reset_mail !== false, ...(body.first === true ? { first: true } : {}),
      ...(typeof body.reset_command === 'string' && body.reset_command ? { resetCommand: body.reset_command } : {}) }
  } catch { return OPEN }   // the server decides in any case: a closed sign-up is refused there
}

export function useEntry(selfHost = config.selfHost) {
  const { backend } = useWorkspace()
  const [entry, setEntry] = useState(selfHost ? null : OPEN)
  const ask = useCallback(async () => {
    if (!selfHost) return OPEN
    const found = await readEntry(backend)
    setEntry(found)
    return found
  }, [backend, selfHost])
  useEffect(() => { ask() }, [ask])
  return { entry, ask }
}
