// The command deck: one window over the whole place. On a computer it is /deck, opened from the main screen; on a phone it
// is also the home (/), so the AI line and the menu (the business, its tasks and work) stand here too.
// A press on a number opens its list under the numbers; that list is a place of the deck ('deck:mails', 'deck:day'), so the
// browser's Back closes it. The windows of the business open over the deck in one centered column.
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, Dock, IconButton, Menu, MenuItem, Popover, StageBackground, Title, Window, WindowLayer } from '@kalmex/ui/react'
import { useAuth } from '../auth/AuthProvider.jsx'
import { useWorkspace } from '../workspace/WorkspaceProvider.jsx'
import { useArrivalNotice } from '../workspace/EmptyWorkspace.jsx'
import { PhoneWelcome } from '../workspace/business-profile/Arrival.jsx'
import { WorkspaceWindows } from '../workspace/WorkspaceWindows.jsx'
import { useFlag } from '../../hooks/useFlag.js'
import { ActionLines } from '../../hud/ActionLines.jsx'
import { usePlaces } from '../places/Places.jsx'
import { isPage, partsOf } from '../places/places.js'
import { chatHref } from '../../lib/chatOutcome.js'
import { formatDate, formatRecent, formatTime, localDay, localeSettings, subscribeLocale } from '../../lib/format.js'
import { useEntranceSystemCheck } from '../../hud/entrance/useEntranceSystemCheck.js'
import { releaseOrbBridge } from '../../hud/entrance/orbBridge.js'
import { AiLine } from '../../hud/HudLamp.jsx'
import { useAiState, lineKey } from '../workspace/aiState.js'
import { useDeck } from './deckStore.js'
import { DayLine, Lite, Numbers } from './Board.jsx'
import { DayList, MailList } from './DeckLists.jsx'
import './deck.css'

// five numbers in a row and the day as a line need this much; under it the numbers stand two by two
const ROOM = '(min-width: 1000px)'
const watchRoom = fn => { const m = matchMedia(ROOM); m.addEventListener('change', fn); return () => m.removeEventListener('change', fn) }
const noRoom = () => !matchMedia(ROOM).matches

function useNow() {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 30000)
    return () => clearInterval(timer)
  }, [])
  return now
}

/** Where the menu of a phone leads: the business and what the computer's main screen has around the orb. */
function PhoneMenu({ open, workspace }) {
  const { t } = useTranslation()
  const [shown, setShown] = useState(false)
  const button = useRef(null)
  const go = name => () => { setShown(false); open(name) }
  return <>
    <IconButton flat ref={button} icon="dots" label={t('deck.menu')} aria-haspopup="menu" aria-expanded={String(shown)} data-testid="deck-menu-btn" onClick={() => setShown(!shown)} />
    {shown && <Popover anchor={button.current} grow="start" label={t('deck.menu')} onClose={() => setShown(false)} data-testid="deck-menu">
      <Menu label={t('deck.menu')}>
        <ActionLines menu onOpen={outcome => go(outcome === 'attention' ? 'work:waiting' : `actions:${outcome}`)()} />
        <MenuItem icon="business" data-wrap-name="" data-testid="business-switcher" onClick={go('businesses')}><Data of="business">{workspace.name}</Data></MenuItem>
        <MenuItem icon="business" data-testid="deck-profile" onClick={go('settings:business-profile')}>{t('businessProfile.title')}</MenuItem>
        <MenuItem icon="tasks" data-testid="deck-tasks" onClick={go('/tasks')}>{t('ws.tasks.title')}</MenuItem>
        <MenuItem icon="tasks" data-testid="deck-work" onClick={go('work')}>{t('hud.work.center')}</MenuItem>
      </Menu>
    </Popover>}
  </>
}

export default function DeckScreen({ computer = false, landing = false }) {
  const { backend, workspace } = useWorkspace()
  const { auth, user } = useAuth()
  const { t } = useTranslation()
  const { place, path, open, back, close, leaveTo } = usePlaces()
  const connectionsFlag = useFlag('connections')
  useSyncExternalStore(subscribeLocale, localeSettings)
  const narrow = useSyncExternalStore(watchRoom, noRoom)
  const now = useNow()
  useArrivalNotice()
  // the window over the deck; an opened list is a place of the deck itself
  const people = place && !isPage(place.name) && partsOf(place.name)[0] !== 'deck' ? place.name : null
  const list = partsOf(path.findLast(p => p.name.startsWith('deck:'))?.name)[1]
  const { store, today, mails, busy, later, asOf } = useDeck(backend, `${user?.id || ''}:${workspace.id}`)
  useEffect(() => { releaseOrbBridge() }, [])
  const entranceCheck = useEntranceSystemCheck({
    ready: landing, backend, personId: user?.id, workspaceId: workspace.id, people, open,
  })
  const aiState = useAiState(backend, workspace.id)
  const aiKey = landing ? lineKey(aiState) : null
  const aiNotice = aiKey ? { state: aiState.state, text: t(aiKey), action: aiState.can_add_key ? t(aiState.state === 'no_key' ? 'hud.ai.line.button' : 'hud.ai.line.look') : null, onAction: () => open('models') } : null
  const openChat = (cid, rid) => leaveTo(cid ? chatHref(cid, rid) : '/chat')
  const openTask = id => open(id ? `/tasks?task=${encodeURIComponent(id)}` : '/tasks')
  const openConnections = connectionsFlag.on ? () => open('connections') : undefined

  // the keyboard goes back to the number a closed list came from
  const page = useRef(null), from = useRef(null)
  const closeList = () => { from.current = list; back() }
  useEffect(() => {
    if (list && narrow) { page.current?.querySelector('[data-k-back]')?.focus({ preventScroll: true }); return }
    if (list || !from.current) return
    page.current?.querySelector(`[data-number="${from.current === 'day' ? 'calendar' : from.current}"]`)?.focus({ preventScroll: true })
    from.current = null
  }, [list, narrow])
  const shut = useRef(null)
  shut.current = list && !people ? closeList : null
  useEffect(() => {
    // Escape closes the list first, then the deck (the window's own key)
    const key = event => {
      if (event.key !== 'Escape' || event.defaultPrevented || !shut.current || document.querySelector('[data-k-pop], .k-dialog')) return
      event.preventDefault()
      shut.current()
    }
    window.addEventListener('keydown', key, true)
    return () => window.removeEventListener('keydown', key, true)
  }, [])

  const press = cell => {
    if (cell.go === 'again') store.again()
    else if (cell.go === 'connect') openConnections?.()
    else if (cell.go === 'mails' || cell.go === 'calendar') {
      const name = cell.go === 'mails' ? 'mails' : 'day'
      if (list === name) closeList()
      else open(`deck:${name}`)
    } else if (cell.go === 'tasks') openTask(cell.task)
    else if (cell.go === 'waiting') { if (cell.newest?.chat_id) openChat(cell.newest.chat_id, cell.newest.request_id); else open('work:waiting') }
    else open('usage')
  }
  // on a phone the deck is the home: it closes only where it was opened from another place
  const behind = path.some(p => isPage(p.name))
  const onClose = behind ? close : computer ? () => leaveTo('/') : undefined
  const drafting = list === 'mails' && mails.rows.filter(row => !row.draft && !later.has(row.id)).length > 1
  const alone = narrow && list
  const wait = today.numbers.some(n => ['calendar', 'tasks'].includes(n.key) && n.state === 'reading') && !today.day.length
  const unread = today.numbers.some(n => ['calendar', 'tasks'].includes(n.key) && n.state === 'unknown')
  const day = localDay(now)
  const chat = (<Button compact variant={drafting ? 'secondary' : 'main'} icon="chat" data-testid="deck-chat" onClick={() => openChat()}>{t('deck.chat')}</Button>)
  return <>
    <StageBackground />
    <main ref={page} data-deck-page="" data-testid="saved-deck" data-dock={aiNotice ? '' : undefined}>
      <Title as="h1" visuallyHidden>{t('deck.title')}</Title>
      <Window id="deck" title={t(alone ? (list === 'mails' ? 'deck.number.mails' : 'deck.today') : 'deck.title')} data-narrow={narrow || undefined}
        onBack={alone ? closeList : undefined} onClose={alone ? undefined : onClose}
        tools={<>
          {!narrow && <strong data-deck-name=""><Data of="business">{workspace.name}</Data></strong>}
          {asOf ? <span data-deck-now="" data-as-of="" role="status">{t('deck.asOf', { time: formatRecent(asOf) })}</span>
            : !narrow && <span data-deck-now=""><Data of="business">{`${formatDate(day, { style: 'weekday' })} ${Number(day.slice(8))} ${formatDate(day, { style: 'month' })}, ${formatTime(now)}`}</Data></span>}
          {!computer && !alone && <PhoneMenu open={open} workspace={workspace} />}
          {chat}
        </>}>
        <article data-board="" data-open={list || undefined}>
          {!alone && <Numbers numbers={today.numbers} day={today.day} open={list} onPress={press} />}
          {list === 'mails' ? <MailList {...{ store, mails, busy, later, narrow }} number={today.numbers.find(n => n.key === 'mails')} onClose={closeList} onOpenChat={openChat} />
            : list ? <DayList day={today.day} unread={unread} now={now} narrow={narrow} onClose={closeList} onTask={openTask} />
              : <><DayLine day={today.day} wait={wait} unread={unread} now={now} narrow={narrow} onTask={openTask} onDay={() => open('deck:day')} /><Lite /></>}
        </article>
      </Window>
    </main>
    {aiNotice ? <Dock><AiLine notice={aiNotice} /></Dock> : null}
    {!computer && !people && <PhoneWelcome />}
    {people && (people !== 'system-check-auto' || entranceCheck) && <WindowLayer data-testid="deck-windows">
      <WorkspaceWindows entranceCheck={entranceCheck} connectionsOn={connectionsFlag.on} onSignOut={() => auth.signOut()} onOpenChat={openChat} />
    </WindowLayer>}
  </>
}
