// The chat's screen with a runtime of its own, for a test that draws the screen alone. In the app the screens above it hold
// the runtime (HudScreen.jsx, PhoneChat.jsx).
import { ChatScreen } from '../src/hud/chat2/ChatScreen.jsx'
import { useChatRuntime } from '../src/hud/chat2/useChatRuntime.js'
import { getWorkspacePerson } from '../src/lib/workspace.js'

const NO_OPTIONS = {}

export default function OwnChatScreen({ backend, delivery = NO_OPTIONS, me = getWorkspacePerson(), ...rest }) {
  const runtime = useChatRuntime({ backend, delivery, me })
  return <ChatScreen runtime={runtime} backend={backend} {...rest} />
}
