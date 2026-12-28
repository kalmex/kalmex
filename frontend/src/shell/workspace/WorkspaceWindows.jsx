// The windows of the open business, in one place for the computer, the phone and the deck: the Businesses menu, Settings
// and My business, Connections, AI models, Usage and spending, Background work, the Action log, Security, What Kalmex may
// do, What Kalmex knows, the System check and what it leads to. Which one is open, where Back leads and what X closes is
// the path of opened places (shell/places/Places.jsx); a window only names the place it opens.
// Two stand beside them: the work of the business ('work', 'work:waiting') and the person's chats ('chats', 'chats:trash').
// `onOpenChat(cid, rid)`: a row of work opens the chat of that work, at its message; `chats`: the props of the chats
// list, on a screen that has a chat; `check`, `onOpenCheck`: a model check that is news, first in the list of work.
//   <WorkspaceWindows entranceCheck connectionsOn onConnectionsView onSignOut onOpenChat chats check onOpenCheck />
import { BusinessesWindow } from './BusinessWindows.jsx'
import { SettingsWindow } from './SettingsWindows.jsx'
import { ModelsWindow } from './ModelsWindow.jsx'
import { ConnectionsWindow } from './ConnectionsWindow.jsx'
import { UsageWindow } from './UsageWindow.jsx'
import { BackgroundWindow } from './BackgroundWindow.jsx'
import { ActionLogWindow } from './ActionLogWindow.jsx'
import { SecurityWindow } from './SecurityWindow.jsx'
import { AgentWindow } from './AgentWindow.jsx'
import { FactsWindow } from './FactsWindow.jsx'
import SystemCheckWindow from '../../hud/entrance/SystemCheckWindow.jsx'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { ChatsWindow } from '../../hud/chat/ChatsWindow.jsx'
import { WorkItems } from '../../hud/work/WorkItems.jsx'
import { OpenItems } from '../../hud/work/OpenItems.jsx'
import { InPlace, usePlaces } from '../places/Places.jsx'
import { partsOf } from '../places/places.js'
import { Window, Text } from '@kalmex/ui/react'
import { useTranslation } from 'react-i18next'

// where a line of the System check leads, by the name the check gives it
const FIX = { update: 'system-update', keys: 'models' }

export function WorkspaceWindows(props) {
  const { place } = usePlaces()
  return place ? <InPlace id={place.id}><Opened name={place.name} {...props} /></InPlace> : null
}

function Opened({ name, entranceCheck, onConnectionsView, connectionsOn = false, onSignOut, onOpenChat, chats, check, onOpenCheck }) {
  const { t } = useTranslation()
  const { backend, workspace } = useWorkspace()
  const { open, onBack, onClose } = usePlaces()
  const bar = { onBack, onClose }
  const [area, part, id] = partsOf(name)
  if (area === 'businesses') return <BusinessesWindow connectionsOn={connectionsOn} onSignOut={onSignOut} />
  // one page for the connected accounts (owner, 27 Dec: two pages had the name Connections); an old link to the other one lands here
  if (area === 'connections' || (area === 'settings' && part === 'connections')) return <ConnectionsWindow {...bar} onView={onConnectionsView} />
  if (area === 'settings') return <SettingsWindow name={name} connectionsOn={connectionsOn} />
  if (area === 'models') return <ModelsWindow {...bar} />
  if (area === 'usage') return <UsageWindow part={part} id={id} onOpenChat={onOpenChat} />
  if (area === 'background') return <BackgroundWindow {...bar} onOpenChat={onOpenChat} />
  // the Action log: 'actions', or 'actions:<outcome>' from one of the home screen's lines (done, waiting, failed)
  if (area === 'actions') return <ActionLogWindow key={name} {...bar} initialOutcome={part} onOpenChat={onOpenChat} />
  if (area === 'security') return <SecurityWindow place={part} />
  if (area === 'agent') return <AgentWindow {...bar} />
  if (area === 'facts') return <FactsWindow {...bar} />
  if (area === 'chats' && chats) return <ChatsWindow {...chats} />
  if (area === 'work') return <div data-hud="work-window"><Window id="work" title={t(part === 'waiting' ? 'chat.card.state.pending' : 'hud.work.center')} {...bar}>
    {part === 'waiting' ? <OpenItems onOpen={onOpenChat} onWork={() => open('work')} />
      : <WorkItems key={workspace?.id} check={check} onOpenCheck={onOpenCheck} onOpenChat={onOpenChat} />}
  </Window></div>
  if (area === 'service') return <Window id="system-service" title={t('check.serviceTitle')} {...bar}><Text>{t('check.serviceHelp')}</Text></Window>
  if (area === 'system-update') return <Window id="system-update" title={t('check.updateTitle')} {...bar}><Text>{t('check.updateHelp')}</Text></Window>
  // the check the person opened, or the one that opened by itself with what it found
  const found = area === 'system-check-auto' ? entranceCheck : null
  if (area === 'system-check' || found) return <SystemCheckWindow key={`${name}:${workspace?.id}`} backend={backend}
    initialRows={found ? found.rows : null} onShown={found?.onShown} {...bar}
    onFix={(target) => open(FIX[target] || target)} />
  return null
}
