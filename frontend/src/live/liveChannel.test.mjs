// The web reader of the live channel: one line per
// browser for a person in a business, the cursor per person and business, reads folded per screen, the visibility and
// network rules, and one line shared by the tabs of a browser. Fakes only (liveFakes.mjs): no backend, no browser.
// Run:  node src/live/liveChannel.test.mjs
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createLiveReader, cursorKey, GATHER_MS, HIDDEN_MS, LEADER_QUIET_MS, SPACING_MS, LIVE_PATH } from './liveChannel.js'
import { fakeBackend, fakeBrowser, fakeClock, fakePage, flush } from './liveFakes.mjs'

const PERSON = '00000000-0000-4000-8000-0000000000a1'
const BIZ_A = '00000000-0000-4000-8000-0000000000b1'
const BIZ_B = '00000000-0000-4000-8000-0000000000b2'
const cursorOf = (person, business, store) => store.get(cursorKey(person, business))

function setup({ person = PERSON, business = BIZ_A, cursors = new Map(), page = fakePage(), clock = fakeClock(), backend = fakeBackend(), browser = null } = {}) {
  const env = { document: page.document, target: page.target, navigator: { ...(browser ? { locks: browser.locks } : {}), get onLine() { return page.navigator.onLine } },
    Channel: browser ? browser.Channel : null, setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout, now: clock.now }
  const reader = createLiveReader({ backend, person, business, env, cursorStore: cursors })
  return { reader, backend, page, clock, cursors, env }
}

/** A subscriber that counts its reads; a read takes `ms` on the fake clock. */
function screen(clock, ms = 0) {
  const s = { reads: 0, args: [], running: 0 }
  s.read = (...args) => {
    s.reads += 1
    s.args.push(args)
    if (!ms) return Promise.resolve()
    s.running += 1
    return new Promise((r) => clock.setTimeout(() => { s.running -= 1; r() }, ms))
  }
  return s
}

const latest = (backend) => backend.lines[backend.lines.length - 1]
const KEEPALIVE = ': keepalive\n\n'

/** Move the clock while the server keeps its open lines alive with a keepalive every 15 s (as the backend does). */
async function alive(clock, backend, ms) {
  for (let left = ms; left > 0; left -= 15000) {
    await clock.advance(Math.min(15000, left))
    for (const line of backend.open()) line.send(KEEPALIVE)
  }
}

test('frames: ready sets the cursor of a line without one, and every mounted screen reads once; a note calls only the subscribers of its kind, with nothing in its hand', async () => {
  const { reader, backend, clock, cursors } = setup()
  const chats = screen(clock), usage = screen(clock)
  reader.subscribe(['chats.chats'], chats.read)
  reader.subscribe(['costs.charges'], usage.read)
  await clock.advance(0)
  assert.equal(backend.lines.length, 1)
  assert.equal(backend.lines[0].path, LIVE_PATH, 'a first connect sends no `after` (from now)')
  assert.equal(backend.lines[0].init.headers['X-Kalmex-Workspace'], BIZ_A, 'the line names its own business')
  latest(backend).send({ type: 'ready', after: 7 })
  latest(backend).send(': keepalive\n\n')
  await clock.advance(10)
  assert.equal(cursorOf(PERSON, BIZ_A, cursors), 7, 'ready.after is the cursor of a line opened from now')
  await clock.advance(SPACING_MS + 10)
  assert.deepEqual([chats.reads, usage.reads], [1, 1], 'a line without a cursor: every mounted screen reads once at ready (a keepalive reads nothing)')
  latest(backend).send(KEEPALIVE)
  await clock.advance(SPACING_MS + 10)
  assert.deepEqual([chats.reads, usage.reads], [1, 1], 'a keepalive reads nothing')
  latest(backend).send({ type: 'note', seq: 8, kind: 'chats.chats', ref: BIZ_B, chat: BIZ_B })
  await clock.advance(SPACING_MS + 10)
  assert.equal(chats.reads, 2)
  assert.equal(usage.reads, 1, 'a note of another kind calls no read')
  assert.deepEqual(chats.args, [[], []], 'the read is called with no argument: a note carries no data')
  assert.equal(cursorOf(PERSON, BIZ_A, cursors), 8)
  reader.stop()
})

test('50 notes of one kind in 1 s give at most 4 reads of a screen, and the last note is read', async () => {
  const { reader, backend, clock } = setup()
  const s = screen(clock, 40)
  const times = []
  reader.subscribe(['chats.chats'], (...a) => { times.push(clock.now()); return s.read(...a) })
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 0 })
  await clock.advance(5)
  const start = clock.now()
  for (let i = 1; i <= 50; i += 1) {
    latest(backend).send({ type: 'note', seq: i, kind: 'chats.chats', ref: null, chat: null })
    await clock.advance(20)
  }
  const lastNote = clock.now() - 20
  await clock.advance(2000)
  assert.ok(s.reads >= 1 && s.reads <= 4, `50 notes in 1 s gave ${s.reads} reads (at most 4)`)
  assert.ok(times[times.length - 1] >= lastNote, 'a read started after the last note')
  for (let i = 1; i < times.length; i += 1) assert.ok(times[i] - times[i - 1] >= SPACING_MS, `reads at ${times.join(', ')} are at least ${SPACING_MS} ms apart`)
  assert.ok(times[0] - start <= GATHER_MS + 20, 'the first read comes within one gather of the first note')
  assert.deepEqual(s.args.filter((a) => a.length), [], 'no read is handed a note')
  reader.stop()
})

test('a note during a read gives exactly one more read after it', async () => {
  const { reader, backend, clock } = setup()
  const s = screen(clock, 500)
  reader.subscribe(['costs.charges'], s.read)
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 3 })
  latest(backend).send({ type: 'note', seq: 4, kind: 'costs.charges', ref: null, chat: null })
  await clock.advance(SPACING_MS + 10)
  assert.equal(s.reads, 1)
  assert.equal(s.running, 1, 'the first read is running')
  latest(backend).send({ type: 'note', seq: 5, kind: 'costs.charges', ref: null, chat: null })
  latest(backend).send({ type: 'note', seq: 6, kind: 'costs.charges', ref: null, chat: null })
  await clock.advance(100)
  assert.equal(s.reads, 1, 'no second read while the first runs')
  await clock.advance(5000)
  assert.equal(s.reads, 2, 'exactly one more read after it')
  reader.stop()
})

test('the cursor is per person and business; another business connects from now, never with the first one\'s cursor', async () => {
  const cursors = new Map()
  const clock = fakeClock()
  const a = setup({ cursors, clock })
  await clock.advance(0)
  latest(a.backend).send({ type: 'ready', after: 5 })
  latest(a.backend).send({ type: 'note', seq: 9, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(10)
  assert.equal(cursorOf(PERSON, BIZ_A, cursors), 9)
  a.reader.stop()
  await clock.advance(10)
  assert.equal(a.backend.open().length, 0, 'the old line is closed')
  const b = setup({ cursors, clock, business: BIZ_B })
  await clock.advance(0)
  assert.equal(b.backend.lines[0].path, LIVE_PATH, 'the new business connects from now: no cursor of the old one')
  assert.equal(b.backend.lines[0].init.headers['X-Kalmex-Workspace'], BIZ_B)
  latest(b.backend).send({ type: 'ready', after: 2 })
  await clock.advance(10)
  assert.equal(cursorOf(PERSON, BIZ_A, cursors), 9, 'the first business keeps its own cursor')
  assert.equal(cursorOf(PERSON, BIZ_B, cursors), 2)
  b.reader.stop()
  const other = setup({ cursors, clock, person: '00000000-0000-4000-8000-0000000000a2' })
  await clock.advance(0)
  assert.equal(other.backend.lines[0].path, LIVE_PATH, 'another person in the same tab connects from now too')
  other.reader.stop()
  const back = setup({ cursors, clock })
  await clock.advance(0)
  assert.equal(back.backend.lines[0].path, `${LIVE_PATH}?after=9`, 'the first business, again, continues from its own cursor')
  back.reader.stop()
})

test('once stopped (a business switch, a sign-out), the line is closed and no screen reads again', async () => {
  const { reader, backend, clock } = setup()
  const s = screen(clock)
  reader.subscribe(['chats.chats'], s.read)
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 1 })
  latest(backend).send({ type: 'note', seq: 2, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(10)
  reader.stop()
  await clock.advance(10 * 60 * 1000)
  assert.equal(s.reads, 0, 'a read that was waiting is dropped with the old business')
  assert.equal(backend.lines.length, 1, 'no reconnect after stop')
  assert.equal(backend.open().length, 0)
  assert.equal(reader.status().stopped, true)
})

test('hidden 5 minutes the line closes; visible again, one reconnect from the cursor and only what changed is read', async () => {
  const { reader, backend, clock, page } = setup()
  const chats = screen(clock), usage = screen(clock), agent = screen(clock)
  reader.subscribe(['chats.chats'], chats.read)
  reader.subscribe(['costs.charges'], usage.read)
  reader.subscribe(['settings.permissions'], agent.read)
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 11 })
  await clock.advance(SPACING_MS)
  chats.reads = usage.reads = agent.reads = 0     // the first line had no cursor: each read once at its ready
  page.hide()
  await alive(clock, backend, HIDDEN_MS - 1000)
  assert.equal(backend.open().length, 1, 'hidden less than 5 minutes: the line stays')
  assert.equal(backend.lines.length, 1, 'the same line')
  await alive(clock, backend, 2000)
  assert.equal(backend.open().length, 0, 'hidden 5 minutes: the line is closed')
  assert.equal(reader.status().asleep, true)
  await clock.advance(60 * 60 * 1000)
  assert.equal(backend.lines.length, 1, 'nothing is tried while the tab sleeps')
  page.show()
  await clock.advance(10)
  assert.equal(backend.lines.length, 2, 'visible again: one reconnect')
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=11`, 'from the cursor')
  latest(backend).send({ type: 'ready', after: 14 })
  latest(backend).send({ type: 'note', seq: 14, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(SPACING_MS * 4)
  assert.deepEqual([chats.reads, usage.reads, agent.reads], [1, 0, 0], 'the replay names what changed, nothing else is read')
  reader.stop()
})

test('a phone back from a short sleep on a silent line connects again at once', async () => {
  const { reader, backend, clock, page } = setup()
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 1 })
  await clock.advance(10)
  page.hide()
  await clock.advance(30000)             // frozen: no byte came (a phone's background tab)
  page.show()
  await clock.advance(10)
  assert.equal(backend.lines.length, 2, 'a line silent past the keepalives is replaced at once')
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=1`)
  reader.stop()
})

test('offline the server is tried and the line waits when it is gone; online one reconnect from the cursor; a reset makes every subscriber read once', async () => {
  const { reader, backend, clock, page } = setup()
  const chats = screen(clock), usage = screen(clock)
  reader.subscribe(['chats.chats'], chats.read)
  reader.subscribe(['costs.charges'], usage.read)
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 20 })
  await clock.advance(SPACING_MS)
  chats.reads = usage.reads = 0                    // the first line had no cursor: each read once at its ready
  backend.gone = true
  page.offline()
  await clock.advance(10)
  assert.equal(backend.open().length, 0, 'offline: the line is closed')
  assert.equal(backend.tries, 2, 'and the server is tried at once')
  await clock.advance(2 * 60 * 1000)
  assert.ok(backend.tries > 3 && backend.tries < 12, `it is tried again with the back-off (${backend.tries})`)
  assert.equal(backend.lines.length, 1)
  backend.gone = false
  page.online()
  await clock.advance(10)
  assert.equal(backend.lines.length, 2, 'online: one reconnect at once')
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=20`)
  latest(backend).send({ type: 'ready', after: 23 })
  latest(backend).send({ type: 'note', seq: 23, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(SPACING_MS * 4)
  assert.deepEqual([chats.reads, usage.reads], [1, 0], 'a short gap replays: the chat list catches up, nothing else reads')
  // 70 minutes away: the notes behind the cursor are gone, the server answers reset
  backend.gone = true
  page.offline()
  await clock.advance(70 * 60 * 1000)
  backend.gone = false
  page.online()
  await clock.advance(10)
  assert.equal(backend.lines.length, 3)
  latest(backend).send({ type: 'ready', after: 40 })
  latest(backend).send({ type: 'reset', after: 40 })
  await clock.advance(SPACING_MS * 4)
  assert.deepEqual([chats.reads, usage.reads], [2, 1], 'reset: every mounted subscriber reads once')
  reader.stop()
})

test('the browser says offline and the server answers, as one on this computer does: the line goes on and brings the next change', async () => {
  const { reader, backend, clock, page } = setup()
  const chats = screen(clock)
  reader.subscribe(['chats.chats'], chats.read)
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 20 })
  await clock.advance(SPACING_MS)
  chats.reads = 0
  page.offline()
  await clock.advance(10)
  assert.equal(backend.open().length, 1, 'connected again without the internet')
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=20`)
  latest(backend).send({ type: 'ready', after: 21 })
  latest(backend).send({ type: 'note', seq: 21, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(SPACING_MS * 2)
  assert.equal(chats.reads, 1)
  await alive(clock, backend, 60000)
  assert.equal(backend.lines.length, 2, 'and it stays that one line')
  reader.stop()
})

test('again reconnects at once from its seq; a dropped line backs off; closed says so in every tab and connects again; a refused line is tried again', async () => {
  const { reader, backend, clock } = setup()
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 2 })
  latest(backend).send({ type: 'again', seq: 3 })
  await clock.advance(10)
  assert.equal(backend.lines.length, 2)
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=3`, 'again: at once, from its seq')
  latest(backend).drop()
  await clock.advance(500)
  assert.equal(backend.lines.length, 2, 'a dropped line waits before it connects again')
  await clock.advance(600)
  assert.equal(backend.lines.length, 3, 'after 1 s')
  latest(backend).send({ type: 'ready', after: 3 })
  const refused = []
  backend.refused = () => refused.push('refused')
  latest(backend).send({ type: 'closed', code: 4403 })
  await clock.advance(1100)
  assert.equal(backend.lines.length, 4, 'closed: connect again after the back-off (a role change keeps the person a member)')
  assert.deepEqual(refused, ['refused'])
  // the stall rule: 45 s without a byte
  latest(backend).send({ type: 'ready', after: 3 })
  await clock.advance(48000)
  assert.ok(backend.lines.length >= 5, 'a silent line is given up after 45 s')
  for (const status of [401, 403]) {
    latest(backend).send({ type: 'ready', after: 3 })
    await clock.advance(10)
    const count = backend.lines.length
    backend.refuse(status)
    latest(backend).drop()
    await clock.advance(10000)
    assert.ok(backend.lines.length > count + 1, `${status}: tried again; the screen that owns the reader stops it`)
    assert.equal(reader.status().stopped, false)
  }
  reader.stop()
})

test('one line per browser: the tabs elect one leader, the others hear its frames; a sleeping leader hands the line over', async () => {
  const browser = fakeBrowser()
  const clock = fakeClock()
  const backend = fakeBackend()
  const one = setup({ browser, clock, backend, cursors: new Map() })
  const two = setup({ browser, clock, backend, cursors: new Map() })
  const a = screen(clock), b = screen(clock)
  one.reader.subscribe(['chats.chats'], a.read)
  two.reader.subscribe(['chats.chats'], b.read)
  await clock.advance(0)
  assert.equal(backend.lines.length, 1, 'two tabs, one line')
  assert.deepEqual([one.reader.status().leading, two.reader.status().leading], [true, false])
  latest(backend).send({ type: 'ready', after: 4 })
  latest(backend).send({ type: 'note', seq: 5, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(SPACING_MS + 10)
  assert.deepEqual([a.reads, b.reads], [1, 1], 'both tabs read their own screens')
  assert.equal(cursorOf(PERSON, BIZ_A, two.cursors), 5, 'the other tab follows the cursor')
  one.page.hide()
  await alive(clock, backend, HIDDEN_MS + 10)
  assert.equal(backend.lines.length, 2, 'the sleeping leader leaves; the visible tab takes the line')
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=5`, 'from the cursor it followed')
  assert.deepEqual([one.reader.status().leading, two.reader.status().leading], [false, true])
  assert.equal(backend.open().length, 1)
  latest(backend).send({ type: 'ready', after: 5 })
  latest(backend).send({ type: 'note', seq: 6, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(SPACING_MS + 10)
  assert.deepEqual([a.reads, b.reads], [1, 2], 'a sleeping tab does not read')
  one.page.show()
  await clock.advance(SPACING_MS + 10)
  assert.equal(a.reads, 2, 'it reads once on waking, the line held by the other tab')
  assert.equal(backend.open().length, 1, 'still one line')
  let refused = 0
  backend.refused = () => { refused += 1 }
  latest(backend).send({ type: 'closed', code: 4403 })
  await clock.advance(10)
  assert.equal(refused, 2, 'the leader and the tab that follows it both ask what they may show now')
  two.reader.stop()
  await clock.advance(10)
  assert.equal(backend.lines.length, 3, 'the leader gone, the remaining tab takes the line')
  assert.equal(one.reader.status().leading, true)
  one.reader.stop()
  await clock.advance(10)
  assert.equal(backend.open().length, 0)
})

test('two tabs hidden 5 minutes close the browser\'s line; both visible again, one reconnect and each reads what changed', async () => {
  const browser = fakeBrowser()
  const clock = fakeClock()
  const backend = fakeBackend()
  const one = setup({ browser, clock, backend, cursors: new Map() })
  const two = setup({ browser, clock, backend, cursors: new Map() })
  const a = screen(clock), b = screen(clock)
  one.reader.subscribe(['chats.chats'], a.read)
  two.reader.subscribe(['settings.permissions'], b.read)
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 9 })
  await clock.advance(SPACING_MS)
  assert.deepEqual([a.reads, b.reads], [1, 1], 'the first line had no cursor: the screens of each tab read once at its ready')
  a.reads = b.reads = 0
  one.page.hide()
  two.page.hide()
  await alive(clock, backend, HIDDEN_MS + 1000)
  assert.equal(backend.open().length, 0, 'no tab wants the line: it is closed')
  const closed = backend.lines.length
  await alive(clock, backend, 60000)
  assert.equal(backend.lines.length, closed, 'nothing tried while both sleep')
  one.page.show()
  two.page.show()
  await clock.advance(10)
  assert.equal(backend.lines.length, closed + 1, 'one reconnect for the browser')
  latest(backend).send({ type: 'ready', after: 10 })
  latest(backend).send({ type: 'note', seq: 10, kind: 'settings.permissions', ref: null, chat: null })
  await clock.advance(SPACING_MS * 4)
  assert.deepEqual([a.reads, b.reads], [0, 1], 'nothing changed for the first tab')
  one.reader.stop()
  two.reader.stop()
})

test('a tab that slept while another kept the line reads everything once if notes came meanwhile, and nothing if none did', async () => {
  const browser = fakeBrowser(), clock = fakeClock(), backend = fakeBackend()
  const one = setup({ browser, clock, backend, cursors: new Map() })
  const two = setup({ browser, clock, backend, cursors: new Map() })
  const b = screen(clock)
  two.reader.subscribe(['chats.chats'], b.read)
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 9 })
  await clock.advance(SPACING_MS)
  const sleep = async () => { two.page.hide(); await alive(clock, backend, HIDDEN_MS + 1000); b.reads = 0 }
  await sleep()
  two.page.show()
  await clock.advance(SPACING_MS * 4)
  assert.equal(b.reads, 0)
  await sleep()
  latest(backend).send({ type: 'note', seq: 10, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(1000)
  assert.equal(b.reads, 0, 'asleep')
  two.page.show()
  await clock.advance(SPACING_MS * 4)
  assert.equal(b.reads, 1)
  assert.equal(backend.lines.length, 1, 'the first tab\'s line served both')
  one.reader.stop()
  two.reader.stop()
})

// ------------------------------------------------------------------ the cursor carried as one value
// Two ways to lose notes with no `reset` are tested here. The cursor moves only when a note, a reset
// or an `again` was applied; every new line starts from it.

test('a reconnect keeps the cursor it sent until the replay is applied; a drop between ready and the replay connects again from the same cursor', async () => {
  const { reader, backend, clock, cursors } = setup()
  const s = screen(clock)
  reader.subscribe(['chats.chats'], s.read)
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 5 })
  await clock.advance(SPACING_MS)
  latest(backend).drop()                                   // a phone's network flap
  await clock.advance(1100)
  assert.equal(backend.lines.length, 2)
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=5`)
  s.reads = 0
  latest(backend).send({ type: 'ready', after: 9 })        // notes 6 to 9 were written meanwhile: `ready` comes first
  await clock.advance(10)
  assert.equal(cursorOf(PERSON, BIZ_A, cursors), 5, 'ready does not move a cursor that was sent: its replay has not come')
  latest(backend).drop()                                   // and the line drops before the replay of 6 to 9 arrives
  await clock.advance(1100)
  assert.equal(backend.lines.length, 3)
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=5`, 'it connects again from the same cursor, never past the replay')
  latest(backend).send({ type: 'ready', after: 9 })
  latest(backend).send({ type: 'note', seq: 7, kind: 'chats.chats', ref: null, chat: null })
  latest(backend).send({ type: 'note', seq: 9, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(SPACING_MS + 10)
  assert.equal(cursorOf(PERSON, BIZ_A, cursors), 9, 'the replay applied moves the cursor')
  assert.equal(s.reads, 1, 'the replayed notes read the screen once (folded)')
  latest(backend).drop()
  await clock.advance(1100)
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=9`)
  // a cursor above the newest (another person's, a stale one): the server says ready, then reset; reset replaces it
  latest(backend).send({ type: 'ready', after: 4 })
  latest(backend).send({ type: 'reset', after: 4 })
  await clock.advance(SPACING_MS + 10)
  assert.equal(cursorOf(PERSON, BIZ_A, cursors), 4)
  assert.equal(s.reads, 2, 'reset: the screen reads once')
  reader.stop()
})

test('a tab that joins asks the leader for its cursor and takes the line over from it; a note of the hand-over gap is read', async () => {
  const browser = fakeBrowser(), clock = fakeClock(), backend = fakeBackend()
  const one = setup({ browser, clock, backend, cursors: new Map() })
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 5 })
  await clock.advance(SPACING_MS)
  const two = setup({ browser, clock, backend, cursors: new Map() })   // opened after the leader's ready, no note since
  const b = screen(clock)
  two.reader.subscribe(['chats.chats'], b.read)
  await clock.advance(10)
  assert.equal(cursorOf(PERSON, BIZ_A, two.cursors), 5, 'the joining tab holds the leader\'s cursor at once (it asked)')
  one.reader.stop()                                                    // the leader tab is closed
  await clock.advance(10)
  assert.equal(backend.lines.length, 2)
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=5`, 'the new leader continues from the cursor')
  latest(backend).send({ type: 'ready', after: 6 })
  latest(backend).send({ type: 'note', seq: 6, kind: 'chats.chats', ref: null, chat: null })   // renamed in the gap
  await clock.advance(SPACING_MS + 10)
  assert.equal(b.reads, 1, 'the change made during the hand-over is read')
  assert.equal(cursorOf(PERSON, BIZ_A, two.cursors), 6)
  two.reader.stop()
})

test('a tab that becomes leader with no cursor reads every mounted screen once, then follows the line', async () => {
  const browser = fakeBrowser(), clock = fakeClock(), backend = fakeBackend()
  const one = setup({ browser, clock, backend, cursors: new Map() })
  await clock.advance(0)
  browser.mute(browser.channels[0])                                    // the leader never answers (it is going away)
  latest(backend).send({ type: 'ready', after: 5 })
  await clock.advance(SPACING_MS)
  const two = setup({ browser, clock, backend, cursors: new Map() })
  const chats = screen(clock), usage = screen(clock)
  two.reader.subscribe(['chats.chats'], chats.read)
  two.reader.subscribe(['costs.charges'], usage.read)
  await clock.advance(10)
  assert.equal(cursorOf(PERSON, BIZ_A, two.cursors), undefined, 'no answer: the tab holds no cursor')
  one.reader.stop()
  await clock.advance(10)
  assert.equal(latest(backend).path, LIVE_PATH, 'no cursor: the new leader connects from now')
  latest(backend).send({ type: 'ready', after: 6 })
  await clock.advance(SPACING_MS + 10)
  assert.deepEqual([chats.reads, usage.reads], [1, 1], 'every mounted screen reads once at ready: a change of the gap is read')
  latest(backend).send({ type: 'note', seq: 7, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(SPACING_MS + 10)
  assert.deepEqual([chats.reads, usage.reads], [2, 1], 'then it follows the line')
  assert.equal(cursorOf(PERSON, BIZ_A, two.cursors), 7)
  two.reader.stop()
})

test('the lock and the channel are named per person and business (kalmex-live:<person>:<business>): two people in one browser never share a line', async () => {
  const browser = fakeBrowser(), clock = fakeClock()
  const OTHER = '00000000-0000-4000-8000-0000000000a2'
  const one = setup({ browser, clock, cursors: new Map() })
  const two = setup({ browser, clock, cursors: new Map(), person: OTHER })
  const a = screen(clock), b = screen(clock)
  one.reader.subscribe(['chats.chats'], a.read)
  two.reader.subscribe(['chats.chats'], b.read)
  await clock.advance(0)
  assert.deepEqual([one.backend.lines.length, two.backend.lines.length], [1, 1], 'each person holds a line of their own')
  assert.deepEqual([...browser.held.keys()].sort(), [`kalmex-live:${PERSON}:${BIZ_A}`, `kalmex-live:${OTHER}:${BIZ_A}`].sort())
  latest(one.backend).send({ type: 'ready', after: 1 })
  latest(two.backend).send({ type: 'ready', after: 1 })
  await clock.advance(SPACING_MS + 10)
  a.reads = b.reads = 0
  latest(one.backend).send({ type: 'note', seq: 2, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(SPACING_MS + 10)
  assert.deepEqual([a.reads, b.reads], [1, 0], 'a note of one person reads only that person\'s screens')
  one.reader.stop()
  two.reader.stop()
})

test('a leader that relays nothing for a keepalive and a margin (frozen) is taken over by a visible tab; the old leader follows', async () => {
  const browser = fakeBrowser(), clock = fakeClock(), backend = fakeBackend()
  const one = setup({ browser, clock, backend, cursors: new Map() })
  const two = setup({ browser, clock, backend, cursors: new Map() })
  const a = screen(clock), b = screen(clock)
  one.reader.subscribe(['chats.chats'], a.read)
  two.reader.subscribe(['chats.chats'], b.read)
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 4 })
  latest(backend).send({ type: 'note', seq: 5, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(SPACING_MS + 10)
  assert.equal(cursorOf(PERSON, BIZ_A, two.cursors), 5)
  await alive(clock, backend, 120000)
  assert.equal(backend.lines.length, 1, 'a leader that says it is alive keeps the line (2 minutes with keepalives only)')
  assert.deepEqual([one.reader.status().leading, two.reader.status().leading], [true, false])
  browser.mute(browser.channels[0])                // the leader relays nothing more: a frozen tab (headless cannot freeze)
  two.page.hide()
  await alive(clock, backend, 45000)
  assert.equal(backend.lines.length, 1, 'a hidden tab does not take the line')
  two.page.show()
  await alive(clock, backend, LEADER_QUIET_MS + 5000)
  assert.equal(backend.lines.length, 2, 'a visible tab took the line over')
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=5`, 'from the browser\'s cursor')
  assert.equal(backend.open().length, 1, 'the old leader closed its line when the lock was taken from it')
  assert.deepEqual([one.reader.status().leading, two.reader.status().leading], [false, true])
  a.reads = b.reads = 0
  latest(backend).send({ type: 'ready', after: 6 })
  latest(backend).send({ type: 'note', seq: 6, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(SPACING_MS + 10)
  assert.deepEqual([a.reads, b.reads], [1, 1], 'both tabs read: the old leader follows the new one')
  one.reader.stop()
  two.reader.stop()
  await clock.advance(10)
  assert.equal(backend.open().length, 0)
})

test('chat and live updates use the shared SSE frame parser', () => {
  const src = fileURLToPath(new URL('..', import.meta.url))
  const found = []
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name)
      if (statSync(path).isDirectory()) { if (name !== 'node_modules') walk(path); continue }
      if (!/\.(m?js|jsx)$/.test(name)) continue
      const text = readFileSync(path, 'utf8')
      if (/function\s+parseEvents\b/.test(text) && !path.endsWith(join('lib', 'sseFrames.js'))) found.push(`${relative(src, path)} (a copy)`)
    }
  }
  walk(src)
  assert.deepEqual(found, [])
  const reader = readFileSync(join(src, 'live', 'liveChannel.js'), 'utf8')
  assert.match(reader, /from '\.\.\/lib\/sseFrames\.js'/)
})

await flush()

test('an extended outage slows attempts, a ready line resets the delay', async () => {
  const { reader, backend, clock } = setup()
  await clock.advance(0)
  for (const ceiling of [1000, 2000, 4000, 8000, 16000, 32000, 40000, 40000]) {
    const n = backend.lines.length
    latest(backend).drop()
    await clock.advance(ceiling * 0.75)
    assert.equal(backend.lines.length, n)
    await clock.advance(ceiling * 0.25 + 1)
    assert.equal(backend.lines.length, n + 1)
  }
  latest(backend).send({ type: 'ready', after: 5 })
  await clock.advance(0)
  latest(backend).drop()
  const count = backend.lines.length
  await clock.advance(1100)
  assert.equal(backend.lines.length, count + 1)
  reader.stop()
})

test('the number the app was given before it read anything is the line\'s first cursor: no screen reads twice for a new line', async () => {
  const page = fakePage(), clock = fakeClock(), backend = fakeBackend(), cursors = new Map()
  const env = { document: page.document, target: page.target, navigator: page.navigator, Channel: null,
    setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout, now: clock.now }
  const reader = createLiveReader({ backend, person: PERSON, business: BIZ_A, after: 41, env, cursorStore: cursors })
  const chats = screen(clock), usage = screen(clock)
  reader.subscribe(['chats.chats'], chats.read)
  reader.subscribe(['costs.charges'], usage.read)
  await clock.advance(0)
  assert.equal(backend.lines[0].path, `${LIVE_PATH}?after=41`)
  latest(backend).send({ type: 'ready', after: 42 })
  latest(backend).send({ type: 'note', seq: 42, kind: 'chats.chats', ref: null, chat: null })      // it changed while the app was opening
  await clock.advance(1000)
  assert.deepEqual([chats.reads, usage.reads], [1, 0])
  reader.stop()
  const later = createLiveReader({ backend, person: PERSON, business: BIZ_A, after: 41, env, cursorStore: cursors })
  await clock.advance(0)
  assert.equal(latest(backend).path, `${LIVE_PATH}?after=42`, 'what this tab has applied since counts more')
  later.stop()
})

test('a screen of one chat hears the notes of that chat and those that name none, not another chat\'s', async () => {
  const { reader, backend, clock } = setup()
  const one = screen(clock), all = screen(clock)
  reader.subscribe(['chats.chats'], one.read, undefined, 'c1')
  reader.subscribe(['chats.chats'], all.read)
  await clock.advance(0)
  latest(backend).send({ type: 'ready', after: 1 })
  await clock.advance(1000)
  const [first, both] = [one.reads, all.reads]
  latest(backend).send({ type: 'note', seq: 2, kind: 'chats.chats', ref: 'c2', chat: 'c2' })
  await clock.advance(1000)
  assert.deepEqual([one.reads - first, all.reads - both], [0, 1])
  latest(backend).send({ type: 'note', seq: 3, kind: 'chats.chats', ref: 'c1', chat: 'c1' })
  await clock.advance(1000)
  latest(backend).send({ type: 'note', seq: 4, kind: 'chats.chats', ref: null, chat: null })
  await clock.advance(1000)
  assert.deepEqual([one.reads - first, all.reads - both], [2, 3])
  reader.stop()
})
