import { useState } from 'react'
import { openConnectionSignIn } from './connectionsClient.js'

/** Open the provider page after the server starts sign-in for the selected connection. */
export function useConnectionSignIn(start) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  async function open() {
    setBusy(true)
    setError(null)
    try {
      const { authorize_url: url } = await start()
      openConnectionSignIn(url)
    } catch (error) {
      setError(error)
      setBusy(false)
    }
  }

  return { busy, error, open }
}
