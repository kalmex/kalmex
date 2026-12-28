// /connections/return: where the browser lands after a provider's sign-in. The backend's
// return address handed the provider's answer on in the URL fragment (never sent to a server). This page takes
// it out of the address bar at once, opens the business the sign-in was started in when another one is open,
// finishes the connection with the signed-in person's own request, and goes back to the Connections window,
// which says how it went. Kit parts only.
import { useEffect, useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Page, Section, Note } from '@kalmex/ui/react'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { chatHref } from '../../lib/chatOutcome.js'
import { backToChat } from '../../lib/connectFromChat.js'
import { businessOfState, createConnectionsClient, keepNotice, readReturn } from './connectionsClient.js'

const PENDING = 'kalmex.connections.pending'

function takeAnswer() {
  const fromAddress = readReturn(typeof window !== 'undefined' ? window.location.hash : '')
  if (fromAddress.state) {
    window.history.replaceState(null, '', window.location.pathname)     // the code leaves the address bar now
    return fromAddress
  }
  try {
    const kept = JSON.parse(sessionStorage.getItem(PENDING) || 'null')
    sessionStorage.removeItem(PENDING)
    return kept || {}
  } catch { return {} }
}

export default function ConnectionReturn() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { workspace, workspaces, openBusiness, backend } = useWorkspace()
  const client = useMemo(() => createConnectionsClient({ backend }), [backend])
  const started = useRef(false)

  useEffect(() => {
    if (started.current || !workspace) return
    started.current = true
    const answer = takeAnswer()
    const back = (notice) => { keepNotice(notice); navigate('/?open=connections', { replace: true }) }
    // the notice keeps codes: the Connections window says them in the language shown when it opens
    if (!answer.state) { back({ kind: 'failed', code: 'return_no_answer' }); return }
    const business = businessOfState(answer.state)
    if (business && business !== workspace.id) {
      const target = (workspaces || []).find((w) => w.id === business)
      if (!target) { back({ kind: 'failed', code: 'return_other_business' }); return }
      // opening another business reloads the page: the answer waits in this tab until it is back
      try { sessionStorage.setItem(PENDING, JSON.stringify(answer)) } catch { /* blocked storage */ }
      openBusiness(target).catch(() => back({ kind: 'failed', code: 'return_other_business' }))
      return
    }
    let chat = null
    client.complete(answer).then((r) => {
      if (r.outcome === 'cancelled') back({ kind: 'cancelled' })
      else if (r.outcome === 'connected' && (chat = backToChat(true))) navigate(chatHref(chat), { replace: true })   // pressed in a chat: back to it
      else back({ kind: r.outcome === 'connected' ? 'connected' : 'partly', label: r.connection ? r.connection.label : '' })
    }).catch((e) => back({ kind: 'failed', code: e && e.code }))   // the code only, never the backend's text
  }, [workspace, workspaces, openBusiness, client, navigate, t])

  return (
    <Page screen>
      <Section label={t('ws.conn.label')} title={t('ws.conn.return.title')}>
        <Note>{t('ws.conn.return.finishing')}</Note>
      </Section>
    </Page>
  )
}
