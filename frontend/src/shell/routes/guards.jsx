// Route guards: protected pages send a logged-out person to log in and bring them back afterwards;
// sign-in pages send a logged-in person on to where they were going.
import { useSyncExternalStore } from 'react'
import { Navigate, useLocation, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthProvider.jsx'
import { Loading } from '../ui/pieces.jsx'
import { loginPathFor, safeNext } from './returnTo.js'
import { guestRedirectHeld, subscribeHold } from '../../hud/entrance/entrance.js'

export function RequireAuth({ children }) {
  const { status, away } = useAuth()
  const location = useLocation()
  if (status === 'loading') return <Loading retrying={away} />
  if (status === 'out') return <Navigate to={loginPathFor(location)} replace />
  return children
}

// a log-in that went through waits a moment on its screen while the form folds into the orb
export function GuestOnly({ children }) {
  const { status, away } = useAuth()
  const [params] = useSearchParams()
  const held = useSyncExternalStore(subscribeHold, guestRedirectHeld, guestRedirectHeld)
  if (status === 'loading') return <Loading retrying={away} />
  if (status === 'in' && !held) return <Navigate to={safeNext(params.get('next'))} replace />
  return children
}
