// The workspace on a phone (feedback item 16): the chat fills the screen. A slim top bar carries the
// open business's name (opens the Businesses window), the chat history and a new chat; the typing box
// sits at the bottom, above the keyboard, inside the safe areas. The orb is not drawn on a phone.
// The windows (Businesses, Settings ...) open as kit pages over the chat, each with Back and X.
// The conversation is the one chat screen (hud/chat2/ChatScreen.jsx) on the agent runtime, the same screen as the
// desktop chat with `phone`; /chat shows this page on a phone. No switch, no second chat. The work of the business
//  is the bar's work button, with its count, and opens the one list of work as a page.
import '../../hud/hud.css'
import { useEffect, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Data, StageBackground, Page, Section, Title, Button, IconButton, Cluster } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { useFlag } from '../../hooks/useFlag.js'
import { resetActivity } from '../../hud/activity.js'
import { ChatScreen } from '../../hud/chat2/ChatScreen.jsx'
import { useChatRuntime } from '../../hud/chat2/useChatRuntime.js'
import { getWorkspacePerson } from '../../lib/workspace.js'
import { useChatFromAddress } from '../../hud/chat2/useChatFromAddress.js'
import { usePlaces } from '../places/Places.jsx'
import { partsOf } from '../places/places.js'
import { entranceArmed } from '../../hud/entrance/entrance.js'
import { releaseOrbBridge } from '../../hud/entrance/orbBridge.js'
import { useEntranceSystemCheck } from '../../hud/entrance/useEntranceSystemCheck.js'
import { EmptyWorkspaceWindow, useArrivalNotice } from './business-profile/Arrival.jsx'
import { WorkspaceWindows } from './WorkspaceWindows.jsx'
import { LanguageSwitch } from '../ui/pieces.jsx'
import { WorkLauncher } from '../../hud/work/WorkLauncher.jsx'
import { ModeMenu } from '../../hud/HudCorner.jsx'
import { useFlowSwitch } from '../../hud/flow/FlowPlaces.jsx'

// A narrow phone with its keyboard open: the bar is one row, and a sixth button leaves the business's name no width. The
// model is chosen in the message box there, and the steps of an answer stand behind its dot.
const TIGHT = '(max-width: 389px) and (max-height: 420px)'
const watchTight = (fn) => { const m = matchMedia(TIGHT); m.addEventListener('change', fn); return () => m.removeEventListener('change', fn) }
const isTight = () => matchMedia(TIGHT).matches

export default function PhoneChat() {
  const { t } = useTranslation()
  const { auth, user } = useAuth()
  const { workspace, backend, settings, formats } = useWorkspace()
  const navigate = useNavigate()
  useArrivalNotice()
  const rt = useChatRuntime({ backend, me: getWorkspacePerson() })
  useChatFromAddress(rt)
  const connectionsFlag = useFlag('connections')
  const [flowOn, setFlowOn] = useFlowSwitch()
  const tight = useSyncExternalStore(watchTight, isTight)
  const { place, open, leaveTo } = usePlaces()
  const people = place?.name || null
  useEffect(() => {
    if (workspace?.id && entranceArmed()) releaseOrbBridge()
  }, [workspace?.id])
  const entranceCheck = useEntranceSystemCheck({
    ready: true, backend, personId: user?.id, workspaceId: workspace?.id, people, open,
  })
  useEffect(() => () => resetActivity(), [])
  if (!workspace) return null

  const openChat = (cid, rid) => { rt.actions.openChat(cid, rid); leaveTo('/chat') }
  const newChat = () => { void rt.actions.newChat(); if (people) leaveTo('/chat') }

  if (people && (people !== 'system-check-auto' || entranceCheck)) {
    return (
      <>
        <StageBackground />
        <Page screen>
          <div className="hud-phone-window-notice" data-k-notice-place="" />
          <Section label={t('ws.label')} titleId="phone-business" title={<Data of="business">{workspace.name}</Data>}>
            <WorkspaceWindows entranceCheck={entranceCheck} connectionsOn={connectionsFlag.on} onSignOut={() => auth.signOut()} onOpenChat={openChat}
              chats={{ chats: rt.chats, current: rt.cid, onOpen: openChat, onNew: newChat, onTrashedCurrent: () => { void rt.actions.newChat() } }} />
            {['work', 'chats'].includes(partsOf(people)[0]) ? null : <LanguageSwitch save={(code) => settings.savePreferences({ language: code })} />}
          </Section>
        </Page>
      </>
    )
  }
  return (
    <>
      <StageBackground />
      <main className="hud-root hud-phone" data-hud="root" data-mode="chat" data-phone="true">
        <Title as="h1" visuallyHidden>{t('hud.tile.chat')}</Title>
        <div className="hud-phone-bar" data-hud="phone-bar">
          <div className="hud-phone-business">
            <Button variant="ghost" vanish={false} data-testid="business-switcher" aria-haspopup="dialog"
              aria-label={t('ws.biz.button', { name: workspace.name })} onClick={() => open('businesses')}><Data of="business">{workspace.name}</Data></Button>
          </div>
          <Cluster>
            <IconButton icon="plus" label={t('hud.chat.newChat')} data-testid="phone-new-chat" onClick={newChat} />
            <IconButton icon="chat" label={t('hud.chatMenu.chats')} aria-expanded="false" vanish={false}
              data-testid="phone-chats" onClick={() => open('chats')} />
            <WorkLauncher open={false} onOpen={() => open('work:waiting')} />
            <IconButton icon="history" label={t('ws.biz.history')} onClick={() => open('/history')} />
            {tight ? null : <ModeMenu onModel={() => open('models')} flowOn={flowOn} onToggleFlow={() => setFlowOn(!flowOn)} />}
            <IconButton icon="close" data-testid="chat-close" data-hud="close-chat" label={t('hud.chat.close')} title={t('hud.chat.closeTitle')}
              onClick={() => navigate('/')} />
          </Cluster>
        </div>
        {/* a notice takes a row of its own under the bar while it shows, so it lies on no words and no button */}
        <div className="hud-phone-notice" data-k-notice-place="" />
        <ChatScreen phone runtime={rt} backend={backend} formats={formats} flowOn={flowOn} onFlowClose={() => setFlowOn(false)} workspaceRole={workspace?.role} onHistory={() => open('/history')}
          onConnections={connectionsFlag.on ? () => open('connections') : null} onModels={() => open('models')} onWork={() => open('work:waiting')} />
        {!rt.rows.length && !rt.outboxRows.length && !rt.oldChat ? (
          <div className="hud-phone-empty" data-hud="phone-empty">
            <EmptyWorkspaceWindow phone onStart={() => {}} />
          </div>
        ) : null}
      </main>
    </>
  )
}
