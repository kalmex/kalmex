// The one chat screen's chats client (hud/chat2/chatsClient.js) carries the chat trash calls:
// rename any chat of my own by its id, list the trash, and trash, restore or delete a chat for good, each on the
// route the backend serves (backend/routers/chats.py), with the route's refusal passed on as the error.
import assert from 'node:assert/strict'
import { createChatsClient } from './chatsClient.js'

const sent = []
let answer = () => Response.json({})
const backend = {
  async json(path) { sent.push(['GET', path]); return [{ id: 'c1', title: 'Old plan', days_left: 29 }] },
  async request(path, options) { sent.push([options.method, path, options.body ? JSON.parse(options.body) : null]); return answer(path) },
}
const chats = createChatsClient({ backend })

answer = () => Response.json({ title: 'Renamed' })
assert.deepEqual(await chats.name('other-chat', ' Renamed '), { ok: true, title: 'Renamed' })
assert.deepEqual(sent.at(-1), ['PATCH', '/chats/other-chat/title', { title: 'Renamed' }])

assert.deepEqual(await chats.trashedChats(), [{ id: 'c1', title: 'Old plan', days_left: 29 }])
assert.deepEqual(sent.at(-1), ['GET', '/chats/trash'])

answer = () => Response.json({ outcome: 'trashed' })
assert.deepEqual(await chats.chatAction('trash', 'c1'), { ok: true })
assert.deepEqual(sent.at(-1), ['DELETE', '/chats/c1', null])
assert.deepEqual(await chats.chatAction('restore', 'c1'), { ok: true })
assert.deepEqual(sent.at(-1), ['POST', '/chats/c1/restore', null])
assert.deepEqual(await chats.chatAction('erase', 'c1'), { ok: true })
assert.deepEqual(sent.at(-1), ['DELETE', '/chats/c1/erase', null])

// a refusal keeps the route's reason (busy, active_schedule, not_found ...) for the window's notice
answer = () => Response.json({ detail: 'busy' }, { status: 409 })
assert.deepEqual(await chats.chatAction('erase', 'c1'), { ok: false, error: 'busy' })
answer = () => { throw new Error('offline') }
assert.deepEqual(await chats.chatAction('trash', 'c1'), { ok: false, error: 'failed' })

// nothing is sent without a chat or for an operation the routes do not have
const before = sent.length
assert.deepEqual(await chats.chatAction('trash', ''), { ok: false, error: 'failed' })
assert.deepEqual(await chats.chatAction('drop', 'c1'), { ok: false, error: 'failed' })
assert.equal(sent.length, before)

console.log('chat2 chats client: rename by id, trash list, trash, restore and delete for good: passed')
