// The version gate of the page. The app shows at once; the server is asked in the background (and again every 30
// minutes and when the tab comes back), and only a clear "update required" replaces the app with the please-update
// screen. No answer never blocks anyone.
import { useEffect, useState } from 'react'
import { BACKEND } from '../../lib/backend'
import { appVersion, checkAppVersion, decide } from '../../lib/appVersion'
import UpdateRequired from './UpdateRequired.jsx'       // a part of the page itself: an outdated page can not load a file any more

const AGAIN_MS = 30 * 60 * 1000

export default function VersionGate({ children, check = checkAppVersion, version = appVersion(), base = BACKEND }) {
  const [answer, setAnswer] = useState(null)
  useEffect(() => {
    let alive = true
    let last = 0
    const run = () => {
      last = Date.now()
      Promise.resolve()
        .then(() => check({ fetcher: (...a) => fetch(...a), base, version }))
        .then((r) => { if (alive && r) setAnswer(r) }, () => { /* no answer never blocks anyone */ })
    }
    run()
    const timer = setInterval(run, AGAIN_MS)
    const back = () => { if (document.visibilityState === 'visible' && Date.now() - last > 60_000) run() }
    document.addEventListener('visibilitychange', back)
    return () => { alive = false; clearInterval(timer); document.removeEventListener('visibilitychange', back) }
  }, [check, base, version])
  if (decide(answer) === 'update') {
    return <UpdateRequired answer={answer} />
  }
  return children
}
