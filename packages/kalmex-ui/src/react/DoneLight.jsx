import { Dot } from './parts.jsx'
import './DoneLight.css'

export function DoneLight({ children }) {
  return <strong className="k-done-light" role="status" aria-live="polite" aria-atomic="true">
    <Dot lead />{children}
  </strong>
}
