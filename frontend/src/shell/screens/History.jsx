// The chat history inside the shell: the person's chats and saved results of
// the open business. It talks through the shell's backend client (the shell's sign-in token and the
// open business on every request), never through the older lib/api.js. Reached from the Businesses
// window ("Chat history"); its Back arrow leads to where it was opened. The screen speaks English and Hebrew
// in its own words (lib/historyThread.js), in the shell's language.
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { usePlaces } from '../places/Places.jsx'
import HistoryScreen from '../../components/history/HistoryScreen.jsx'
import { createHistoryApi } from '../../lib/historyApi.js'
import { chatHref, TRASH_HREF } from '../../lib/chatOutcome.js'
import { openItemHref } from '../../hud/chat2/rows/OpenItemsLine.jsx'
import { useWorkspace } from '../workspace/WorkspaceProvider.jsx'

export default function History() {
  const { backend } = useWorkspace()
  const { i18n } = useTranslation()
  const { leaveTo } = usePlaces()
  const api = useMemo(() => createHistoryApi(backend), [backend])
  return <HistoryScreen api={api} lang={i18n.language} onContinue={id => leaveTo(chatHref(id))} onOpenTrash={() => leaveTo(TRASH_HREF)}
    onOpenItem={item => leaveTo(openItemHref(item))} />
}
