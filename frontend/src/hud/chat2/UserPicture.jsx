import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Cluster, FormRow, Icon, useKalmex, IconButton } from '@kalmex/ui/react'
import { onAnyTab, tellOtherTabs } from '../../lib/tabs.js'

const Profile = createContext(null)
const CHANGED = 'kalmex-picture-changed'
const FRESH_MS = 5 * 60 * 1000       // back in the window, pictures older than this are read again
const validPicture = value => typeof value === 'string' && /^data:image\/jpeg;base64,[A-Za-z0-9+/]+=*$/.test(value)

// Share a read among all visible rows by this author. Drop the results on
// focus or scope change. Member images never go into the chat or its history.
function memberReader(backend, scope) {
  const requests = new Map()
  return author => {
    if (!requests.has(author)) {
      const path = `/profile/picture?person_id=${encodeURIComponent(author)}`
      requests.set(author, backend.json(path, { expectedScope: scope, cache: 'no-store' })
        .then(result => validPicture(result?.picture) && scope === backend.readScope() ? result.picture : null)
        .catch(() => null))
    }
    return requests.get(author)
  }
}

function MemberPicture({ author, read }) {
  const [result, setResult] = useState(null)
  useEffect(() => {
    if (!read || !author) return
    let alive = true
    read(author).then(picture => { if (alive) setResult({ author, read, picture }) })
    return () => { alive = false }
  }, [read, author])
  const picture = read && result?.read === read && result.author === author && result.picture
  return <span data-other-person="">{picture ? <img src={picture} alt="" /> : <Icon name="person" />}</span>
}

// One reader and file picker for the entire transcript and Settings. Only the
// server's normalized picture enters the UI, never a local preview or filename.
export function PictureProvider({ backend, person, workspace, children }) {
  const { t } = useTranslation()
  const { toast } = useKalmex()
  const input = useRef(null)
  const pending = useRef(null)
  const [state, setState] = useState({})
  const scope = person && workspace ? JSON.stringify([person, workspace]) : null
  const [members, refreshMembers] = useState(null)
  const readMember = members?.scope === scope && members.backend === backend ? members.read : null
  const { picture, busy, unavailable } = state.scope === scope ? state : {}

  async function change(method, file) {
    if (!scope || scope !== backend.readScope() || pending.current?.writing) return
    if (file?.size > 2 * 1024 * 1024) return toast(t('profile.tooLarge'))
    pending.current?.controller.abort()
    const controller = new AbortController()
    const writing = method !== 'GET'
    pending.current = { controller, writing }
    if (writing) setState(old => ({ ...old, busy: true }))
    const active = () => !controller.signal.aborted && scope === backend.readScope()
    try {
      const result = await backend.json('/profile/picture', {
        method, expectedScope: scope, cache: 'no-store', signal: controller.signal,
        ...(file && { body: file, headers: { 'Content-Type': 'application/octet-stream' } }),
      })
      if (!active()) return
      if (result?.picture !== null && !validPicture(result?.picture)) {
        throw new Error()
      }
      setState({ scope, picture: result.picture })
      if (writing) {
        toast(t('ws.settings.savedShort'))
        tellOtherTabs(CHANGED)
      }
    } catch (error) {
      if (!active()) return
      if (!writing) setState({ scope, unavailable: true })
      else {
        setState(old => ({ ...old, busy: false }))
        toast(error.status === 413 ? t('profile.tooLarge') : error.status === 422 ? t('profile.invalid') : t('profile.failed'))
      }
    } finally {
      if (pending.current?.controller === controller) pending.current = null
    }
  }

  useEffect(() => {
    setState({ scope })
    if (!scope) {
      refreshMembers(null)
      return
    }
    let read = 0
    const refresh = () => {
      read = Date.now()
      refreshMembers({ scope, backend, read: memberReader(backend, scope) })
      change('GET')
    }
    refresh()
    const back = () => { if (Date.now() - read > FRESH_MS) refresh() }
    const off = onAnyTab(CHANGED, refresh)
    window.addEventListener('focus', back)
    return () => {
      off()
      window.removeEventListener('focus', back)
      pending.current?.controller.abort()
      pending.current = null
    }
  }, [backend, scope])

  return <Profile.Provider value={scope && {
    picture, busy, unavailable, readMember, pick: () => input.current?.click(), remove: () => change('DELETE'),
  }}>
    {children}
    {scope && <input key={scope} ref={input} type="file" hidden accept="image/jpeg,image/png,image/webp"
      onChange={event => {
        const file = event.target.files?.[0]
        event.target.value = ''
        if (file) change('PUT', file)
      }} />}
  </Profile.Provider>
}

export function UserPicture({ readOnly = false, author }) {
  const { t } = useTranslation()
  const profile = useContext(Profile)
  if (readOnly || !profile) return <MemberPicture author={author} read={profile?.readMember} />
  const label = profile.picture ? t('profile.replace') : t('profile.upload')
  return <Button variant="picture" data-user-picture="" aria-label={label} title={label}
    disabled={profile.busy} onClick={profile.pick}>
    {profile.picture ? <img alt="" src={profile.picture} /> : <Icon name="person" />}
  </Button>
}

export function PictureField() {
  const { t } = useTranslation()
  const profile = useContext(Profile)
  if (!profile) return null
  return <FormRow label={t('profile.title')} note={profile.unavailable ? t('profile.unavailable') : t('profile.hint')}>
    <Cluster>
      <UserPicture />
      <Button compact disabled={profile.busy} onClick={profile.pick}>
        {profile.picture ? t('profile.replace') : t('profile.upload')}
      </Button>
      {(profile.picture || profile.unavailable) && <IconButton icon="trash" label={t('profile.remove')} disabled={profile.busy} onClick={profile.remove} />}
    </Cluster>
  </FormRow>
}
