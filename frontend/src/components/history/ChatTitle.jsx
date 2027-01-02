// A chat's title on any screen: the title the chat was given is someone's data and is
// drawn through the one data part; a chat with no title of its own yet shows the screen's own line for it.
// custom: the person named the chat (the stored title is shown as it is, even when it reads like the placeholder, and
// it is the person's words); otherwise the title was written by the model.
import { Data } from '../../lib/kit'
import { useTranslation } from 'react-i18next'
import { ownTitle } from '../../lib/historyThread'

export function ChatTitle({ title, custom }) {
  const { t } = useTranslation()
  const own = custom ? String(title || '') : ownTitle(title)
  return own ? <Data of={custom ? 'person' : 'model'}>{own}</Data> : t('history.untitled')
}
