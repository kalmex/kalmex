// What a screen shows instead of a chat or a chat item that cannot be opened (S14 - CHAT-TRASH-LAND-FIX, checks M2 and
// M3): the outcome of lib/chatOutcome.js in its one set of words. A chat in my trash: Restore. A chat item (a Result,
// a receipt) that cannot be given: the same line for everyone, with a way to the Trash. Every screen that opens one
// draws a gone one only with this part (lib/chatOutcome.test.mjs holds them to it). Kit parts only.
import { useTranslation } from 'react-i18next'
import { Button, Cluster, Note } from '../lib/kit'
import { OUTCOME_WORDS } from '../lib/chatOutcome.js'
import { usePlaces } from '../shell/places/Places.jsx'

export function ChatOutcome({ outcome, onRestore, onOpenTrash, busy = false }) {
  const { t } = useTranslation()
  const { open } = usePlaces()
  const state = outcome && outcome.state
  if (state === 'unavailable') {
    return (
      <Cluster role="status" data-testid="chat-outcome" data-outcome={state}>
        <Note>{t(OUTCOME_WORDS.unavailable)}</Note>
        <Button variant="secondary" data-testid="chat-outcome-trash" onClick={onOpenTrash || (() => open('chats:trash'))}>{t(OUTCOME_WORDS.openTrash)}</Button>
      </Cluster>
    )
  }
  if (state !== 'trashed' && state !== 'not_found') return null
  return (
    <Cluster role="status" data-testid="chat-outcome" data-outcome={state}>
      <Note>{t(OUTCOME_WORDS[state])}</Note>
      {state === 'trashed' && onRestore
        ? <Button variant="secondary" disabled={busy} data-testid="chat-outcome-restore" onClick={onRestore}>
            {t(OUTCOME_WORDS.restore)}
          </Button>
        : null}
    </Cluster>
  )
}
