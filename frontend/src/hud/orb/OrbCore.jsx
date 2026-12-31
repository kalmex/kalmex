// The particles of the orb, loaded by themselves once the screen stands. They are decoration: when their file does not come
// (offline, or a page left open over an update), the screen stays as it is without them, and they are asked for again.
import { useEffect, useState } from 'react'

const AGAIN = 15_000
let Core = null

export default function OrbCore(props) {
  const [ready, setReady] = useState(() => Core !== null)
  useEffect(() => {
    if (ready) return undefined
    let here = true, timer = 0
    const load = () => {
      clearTimeout(timer)
      import('./KalmexCore3D.jsx').then(
        (file) => { Core = file.default; if (here) setReady(true) },
        () => { if (here) timer = setTimeout(load, AGAIN) })
    }
    load()
    window.addEventListener('online', load)
    return () => { here = false; clearTimeout(timer); window.removeEventListener('online', load) }
  }, [ready])
  return ready ? <Core {...props} /> : null
}
