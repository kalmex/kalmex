// The signed-in person for the whole app: { status, session, user, auth, ended, away }.
// status: "loading" until the stored session is read, then "in" or "out". Only a clear answer makes it "out": while the
// sign-in service cannot be reached the page waits, says so (away) and asks again. ended: "out" because this sign-in
// was ended somewhere else (another device, another tab, a new password), not by Log out here; the log-in screen says so.
import { createContext, useContext, useEffect, useMemo, useState } from 'react'
import { forgetPasswordPause } from './passwordPause.js'

const AuthContext = createContext(null)

export function AuthProvider({ client, children }) {
  const [state, setState] = useState(() => ({ status: client.initialStatus ? client.initialStatus() : 'loading', session: null }))

  useEffect(() => {
    let alive = true
    let timer = null
    const read = () => client.getSession().then(({ session, away }) => {
      if (!alive) return
      if (away) { setState((was) => (was.status === 'in' ? was : { status: 'loading', session: null, away: true })); timer = setTimeout(read, 3000) }
      else setState({ status: session ? 'in' : 'out', session })
    })
    read()
    const off = client.onChange((session, event, ended) => {
      if (!alive) return
      if (session) setState({ status: 'in', session })
      else if (event === 'SIGNED_OUT') setState((was) => ({ status: 'out', session: null, ended: was.ended || (was.status === 'in' && !!ended) }))
    })
    return () => { alive = false; clearTimeout(timer); off() }
  }, [client])

  useEffect(() => {
    if (state.status === 'in') forgetPasswordPause()
  }, [state.status])

  const value = useMemo(() => ({
    status: state.status,
    session: state.session,
    user: state.session?.user || null,
    auth: client,
    ended: !!state.ended,
    away: !!state.away
  }), [state, client])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const v = useContext(AuthContext)
  if (!v) throw new Error('useAuth needs <AuthProvider>')
  return v
}
