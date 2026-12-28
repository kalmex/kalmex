"""The one stream of a chat in the new flow (CONTRACT 2.3 to 2.5): GET /brain/v2/chats/{cid}/stream?after=<seq>.

A connection gets, in order:
  1. `ready` with the newest seq the server replays up to;
  2. every stored event with seq > after, in seq order (a reload, after=0, gets the newest REPLAY_LIMIT), each with
     its long text filled in from its row when the event left it there;
  3. for every request of the chat that is writing right now, one text frame at offset 0 with its whole text so far;
  4. live: new events as they are stored, and text frames from the offset the connection already has. Every text
     frame names its writer (`by`: the conversation before the outcome, the work while it runs). Once the connection
     has sent the commit of a writer's words (request.outcome / ack.committed for the conversation, answer.committed
     or an end state for both) it never sends that writer's words of that request again, from memory or from the
     record: the committed text is the only copy after it. Words in memory are sent only while the record says their
     writer still writes (the conversation's while the request is received, the work's while it is working), as read
     before the events at this connection's latest poll, so a connection that starts after the commit never gets them
     either; no word is added once the writer begins its commit (LiveText.committing, set before the outcome is
     written), so late words never reach anyone; the writer stops saving before it commits and ends its words right after, and the database keeps no
     live words of a committed part. A connection that has read every stored event sends this process's new words at
     once when it is woken, before its next reads, so a slow database never holds them until after the commit (fix
     round 3). Text written
     by this process is sent from memory (LiveText); text written by another process or the worker is read from the
     record (kalmex_requests.live_text). A read every POLL_ACTIVE seconds while a request of the chat is open, every
     POLL_IDLE seconds otherwise, and at once when this process wrote something (wake). After WINDOW seconds with
     nothing to send it ends with `again`; a keepalive comment every KEEPALIVE seconds.

Nothing here writes or calls a model: following is a read, so a reload, a second tab or a retry never causes a second
answer. Ordering and idempotency are the record's: seq is gapless per chat, every event states its whole object, and
the screen applies an event only when its seq is above its cursor. A text frame names its offset, so a resumed stream
never doubles text; the committed answer replaces the streamed one.
"""
from __future__ import annotations

import asyncio
import threading
import time

from services.brain import events as ev
from services.brain.record import EVENT_PAGE, REPLAY_LIMIT

POLL_ACTIVE = 0.25
POLL_IDLE = 2.0
WINDOW = 60.0
KEEPALIVE = 15.0
SAVE_EVERY = 0.3
HEARTBEAT = 5.0
OPEN_EVERY = 0.1            # while a read of the database runs: how often what opens now is looked for


# ------------------------------------------------------------------ text written by this process

class LiveText:
    """The words one request is writing in this process, by part; followers of the chat are woken on every change."""

    def __init__(self, request_id: str, conversation_id: str, by: str = 'conversation'):
        self.request_id, self.conversation_id = str(request_id), str(conversation_id)
        self.by = by                     # the conversation (before the outcome) or the work (while it runs)
        self.part = 'answer'
        self.text = ''
        self.key: tuple[int, int] | None = None     # (generation, attempt) of the B5 role's words; None: B3's writer
        self.ended = False
        self.doing: tuple = ()           # the tools that run now, for a screen that waits for the first word
        self.open: str | None = None     # what the person asked to open: a browser allows it only soon after their press
        self.picture: dict | None = None        # the picture this answer makes: its size, then its id
        # set by the writer before it writes its outcome (the saver stops at the same point): from then on these words
        # are never sent by a connection that has not sent them yet, so the committed text is the only copy after it
        self.committing = False
        self.changed = time.monotonic()

    def add(self, piece: str, part: str = 'answer', key: tuple[int, int] | None = None) -> None:
        if not piece or self.ended or self.committing:
            return
        with _lock:
            if part != self.part or key != self.key:
                self.part, self.text, self.key = part, '', key
            self.text += piece
            self.changed = time.monotonic()
        wake(self.conversation_id)

    def does(self, tools) -> None:
        self.doing = tuple(tools)
        wake(self.conversation_id)

    def opens(self, address: str) -> None:
        self.open = address
        wake(self.conversation_id)

    def draws(self, picture: dict | None) -> None:
        self.picture = picture
        wake(self.conversation_id)

    def drop(self, key: tuple[int, int]) -> None:
        """The words of `key` will not stand (the role's drop frame): nothing of them is sent from memory again."""
        with _lock:
            if self.key == key:
                self.text = ''
            self.changed = time.monotonic()
        wake(self.conversation_id)

    def commit_begins(self) -> None:
        with _lock:
            self.committing = True

    def snapshot(self) -> tuple[str, str, tuple[int, int] | None] | None:
        """(part, text, key) while these words are being written, else None (they ended). No word is added once the
        commit began, so a snapshot never holds a word written after it."""
        with _lock:
            return None if self.ended else (self.part, self.text, self.key)

    def end(self) -> None:
        with _lock:
            self.ended = True
        wake(self.conversation_id)


_lock = threading.Lock()
_live: dict[str, LiveText] = {}
_waiters: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}


def live_start(request_id: str, conversation_id: str, by: str = 'conversation') -> LiveText:
    with _lock:
        live = _live.get(str(request_id))
        if live is None or live.ended or live.by != by:
            live = _live[str(request_id)] = LiveText(request_id, conversation_id, by)
        return live


def live_end(request_id: str) -> None:
    with _lock:
        live = _live.pop(str(request_id), None)
    if live is not None:
        live.end()


def live_in(conversation_id: str) -> list[LiveText]:
    with _lock:
        return [x for x in _live.values() if x.conversation_id == str(conversation_id) and not x.ended]


class Steps:
    """The steps of one answer, or of one background job, while this process makes them (services/mind/flow.py)."""

    def __init__(self, name: str, conversation_id: str):
        self.name, self.conversation_id = str(name), str(conversation_id)
        self.steps: dict[int, tuple] = {}       # step -> (its newest change, the step as it stands, when)
        self.changes = 0

    def step(self, step: dict) -> None:
        with _lock:
            self.changes += 1
            self.steps[step['n']] = (self.changes, step, time.monotonic())
        wake(self.conversation_id)

    def after(self, change: int) -> tuple[int, list[dict]]:
        with _lock:
            news = sorted((x for x in self.steps.values() if x[0] > change), key=lambda x: x[0])
        # a step that runs says for how long already: a screen opened half way counts on from there
        return self.changes, [{**s, 'ran': int((time.monotonic() - at) * 1000)} if s['state'] == 'running' else s for _, s, at in news]


_steps: dict[str, Steps] = {}


def steps_start(name: str, conversation_id: str) -> Steps:
    """`name`: the request of an answer, the card of a background job. A job taken up again starts its own."""
    steps = Steps(name, conversation_id)
    with _lock:
        _steps[steps.name] = steps
    return steps


def steps_end(steps: Steps) -> None:
    """The record holds them now."""
    with _lock:
        if _steps.get(steps.name) is steps:
            del _steps[steps.name]


def steps_in(conversation_id: str) -> list[Steps]:
    with _lock:
        return [x for x in _steps.values() if x.conversation_id == str(conversation_id)]


def wake(conversation_id: str) -> None:
    """Something of this chat changed in this process: every follower reads at once."""
    with _lock:
        waiters = list(_waiters.get(str(conversation_id), ()))
    for loop, event in waiters:
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:            # that loop is closed
            pass


class _Waiter:
    def __init__(self, conversation_id: str):
        self.cid = str(conversation_id)
        self.event = asyncio.Event()
        self.entry = (asyncio.get_running_loop(), self.event)

    def __enter__(self):
        with _lock:
            _waiters.setdefault(self.cid, []).append(self.entry)
        return self

    def __exit__(self, *exc):
        with _lock:
            items = _waiters.get(self.cid, [])
            if self.entry in items:
                items.remove(self.entry)
            if not items:
                _waiters.pop(self.cid, None)

    async def wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass
        self.event.clear()


class Saver:
    """Saves the words being written to the record at most every SAVE_EVERY seconds, and a heartbeat every HEARTBEAT
    seconds while nothing new came, so another process can follow them and a dead writer is seen."""

    def __init__(self, record, live: LiveText):
        self.record, self.live = record, live
        self.saved = (None, None)
        self.at = 0.0
        self.closed = False
        self._writing = threading.Lock()     # held while one save is on its way to the record

    def close(self) -> None:
        """No save after this returns: it waits for a save on its way (cancelling the task would not stop a save
        already running in its thread), and every later save does nothing. Thread-safe; called before the outcome."""
        with self._writing:
            self.closed = True

    def _write(self, part: str, text: str) -> bool:
        with self._writing:
            if self.closed:
                return False
            self.record.live(self.live.request_id, part, text, self.live.by)
            return True

    def write_now(self, write) -> bool:
        """One save by the caller's own function (the B5 role names its lease and attempt), never after close."""
        with self._writing:
            if self.closed:
                return False
            write()
            return True

    async def run(self) -> None:
        try:
            while not self.live.ended and not self.closed:
                await asyncio.sleep(SAVE_EVERY)
                await self.save()
        except asyncio.CancelledError:
            pass

    async def save(self, force: bool = False) -> None:
        now = (self.live.part, self.live.text)
        # the words when they changed, else a heartbeat every HEARTBEAT seconds (also while the model still thinks
        # or the request waits its turn): a writer that stops saving is gone after 45 s (kalmex_request_begin)
        if self.closed:
            return
        if now != self.saved or force or time.monotonic() - self.at >= HEARTBEAT:
            try:
                if await asyncio.to_thread(self._write, now[0], now[1]):
                    self.saved, self.at = now, time.monotonic()
            except Exception:  # noqa: BLE001 - the next save tries again; the committed answer is the one that stands
                pass


# ------------------------------------------------------------------ following a chat

def _receipt_outcome(event: dict) -> dict:
    """A completed handler may have no confirmation from its provider, including in saved older events."""
    if event['type'] != 'receipt.recorded':
        return event
    data = event['data']
    said = data.get('told') or {}
    if said.get('state') != 'done':
        return event
    from services.agent.receipts import told
    result = told({'kind': data.get('kind'), 'status': said['state'], 'detail': said})
    return {**event, 'data': {**data, 'told': {**said, 'state': result.state, 'outcome': result.outcome,
                                               **({'reason_code': result.code} if result.code else {})}}}


def _filled(record, batch: list[dict]) -> list[dict]:
    batch = [_receipt_outcome(e) for e in batch]
    need = [e['request_id'] for e in batch if e.get('request_id') and (
        (e['type'] == 'request.received' and e['data'].get('message') is None)
        or (e['type'] == 'answer.committed' and e['data'].get('text') is None))]
    if not need:
        return batch
    texts = record.texts(need)
    out = []
    for e in batch:
        message, answer = texts.get(str(e.get('request_id')), (None, None))
        if e['type'] == 'request.received' and e['data'].get('message') is None and message is not None:
            e = {**e, 'data': {**e['data'], 'message': message}}
        elif e['type'] == 'answer.committed' and e['data'].get('text') is None and answer is not None:
            e = {**e, 'data': {**e['data'], 'text': answer}}
        out.append(e)
    return out


async def follow(record, conversation_id: str, after: int = 0, *, window: float = WINDOW, poll_active: float = POLL_ACTIVE,
                 poll_idle: float = POLL_IDLE, keepalive: float = KEEPALIVE, local: bool = True, steps: bool = False):
    """The frames of one connection (see the module's text). `record` reads with the caller's own token. `local`
    False: a connection served as by another process (it reads every word from the record, none from this process's
    memory; the two-reader tests). `steps`: the reader is the chat's author, so the steps of an answer and of a job go with it."""
    cid = str(conversation_id)
    newest = await asyncio.to_thread(record.newest_seq)
    cursor = max(0, int(after or 0))
    if cursor == 0 and newest > REPLAY_LIMIT:
        cursor = newest - REPLAY_LIMIT
    cursor = min(cursor, newest)
    yield ev.ready(newest)
    # (request, writer) -> [key, part, characters this connection has]: key (generation, attempt) of the B5 role's words
    # (P3A-FRAMES-NOTE 5), None for B3's writer and the work. A newer key than the one sent: the new key's words
    # from offset 0, which take the place of the old ones; an older key is never sent (an old writer's words never come back). The same
    # key with fewer characters than sent is that key's drop (the role's LiveText.drop here, its leased drop save in
    # the record for another process: P3A-DESIGN 8, K4): a drop of the key once, and its words never come back
    sent: dict[tuple[str, str], list] = {}
    dropped: set[tuple[str, tuple]] = set()      # (request, key) this connection sent a drop of
    closed: set[tuple[str, str]] = set()        # (request, writer) whose words this connection has seen committed

    def text_frames(parts: list[dict]):
        frames = []
        for p in parts:
            rid, by = p['request_id'], p['by']
            if (rid, by) in closed:
                continue                       # committed: the committed text stands, its words never come back
            key = p.get('key') if by == 'conversation' else None
            text = p.get('text') or ''
            have = sent.get((rid, by))
            if key is not None and (rid, key) in dropped:
                continue                       # a dropped key's words never come back
            if have is not None and have[0] == key and key is not None and len(text) < have[2]:
                frames.append(ev.drop_frame(rid, have[1], generation=key[0], attempt=key[1]))
                dropped.add((rid, key))
                sent[(rid, by)] = [key, have[1], 0]
                continue
            if have is not None and have[0] != key:
                if (key or (0, 0)) < (have[0] or (0, 0)):
                    continue                   # an older writer or attempt: never sent again
                if have[0] is not None and have[2] > 0:
                    # words of the newer key take the place of the older ones by themselves; a drop before them would leave the
                    # screen empty for a moment
                    if not text:
                        frames.append(ev.drop_frame(rid, have[1], generation=have[0][0], attempt=have[0][1]))
                    dropped.add((rid, have[0]))
                have = None
            if have is not None and have[1] != p['part']:
                have = None
            at = have[2] if have is not None else 0
            if len(text) > at:
                extra = {'generation': key[0], 'attempt': key[1]} if key is not None else {}
                frames.append(ev.text_frame(rid, p['part'], at, text[at:], by=by, **extra))
                sent[(rid, by)] = [key, p['part'], len(text)]
            elif have is None and key is not None:
                sent[(rid, by)] = [key, p['part'], 0]
        return frames

    def closing_drops(event: dict) -> list[dict]:
        """Before the event that commits or ends the conversation's words of a request: a drop of the key this
        connection still shows words of, unless the commit keeps them (outcome answer for part answer, delegate for
        part ack: the committed text replaces them). So a drop the role sent just before its commit reaches this
        screen even when this connection read the commit first (K4)."""
        rid, t, d = str(event.get('request_id') or ''), event['type'], event.get('data') or {}
        have = sent.get((rid, 'conversation'))
        if not rid or have is None or have[0] is None or have[2] <= 0 or (rid, 'conversation') in closed:
            return []
        if t == 'request.outcome':
            kept = {'answer': 'answer', 'delegate': 'ack'}.get(d.get('outcome'))
        elif t in ('ack.committed', 'answer.committed') or (t == 'request.state' and d.get('state') != 'received'):
            kept = 'ack' if t == 'ack.committed' else 'answer' if t == 'answer.committed' else None
        else:
            return []
        if kept == have[1]:
            return []
        dropped.add((rid, have[0]))
        sent[(rid, 'conversation')] = [have[0], have[1], 0]
        return [ev.drop_frame(rid, have[1], generation=have[0][0], attempt=have[0][1])]

    def committed(event: dict) -> None:
        rid, t, state = str(event.get('request_id') or ''), event['type'], (event.get('data') or {}).get('state')
        if not rid:
            return
        if t in ('request.outcome', 'ack.committed') or (t == 'request.state' and state == 'working'):
            closed.add((rid, 'conversation'))
        elif t == 'answer.committed' or (t == 'request.state' and state not in ('received', 'working')):
            closed.update({(rid, 'conversation'), (rid, 'work')})

    def memory() -> dict:
        """This process's words, as they stand now (LiveText.snapshot): never a word added after its commit began. A
        connection sends them only while it has not sent that writer's commit (`closed`) and the record still showed
        the writer writing at its latest read, so they always come before the commit on a connection."""
        out = {}
        for x in (live_in(cid) if local else ()):
            snap = x.snapshot()
            if snap is not None:
                out[x.request_id] = {'request_id': x.request_id, 'part': snap[0], 'text': snap[1], 'by': x.by,
                                     'key': snap[2]}
        return out

    doing: dict[str, tuple] = {}               # request -> the tools this connection said run now, and what opens

    def doing_frames() -> list[dict]:
        """The tools that run now, what the person asked to open and the picture being made, once per change, from this process's memory."""
        frames = []
        for x in live_in(cid) if local else ():
            if (now := (x.doing, x.open if steps else None, x.picture)) != doing.get(x.request_id, ((), None, None)):
                doing[x.request_id] = now
                frames.append({'type': 'doing', 'request_id': x.request_id, 'tools': list(now[0]), **({'open': now[1]} if now[1] else {}),
                               **({'picture': now[2]} if now[2] else {})})
        return frames

    stepped: dict = {}                         # steps -> the newest change of them this connection said
    caught_up = False                          # every stored event up to the newest read once
    writing: dict[str, str] = {}               # request -> its writer, as the record showed it at the last read
    with _Waiter(cid) as waiter:
        quiet_since = time.monotonic()
        last_byte = time.monotonic()
        while True:
            # fix round 3: words this process writes go out as soon as they come, before the reads below, so a slow
            # database never holds them back until after their commit. Only on a connection that has read every stored
            # event (what it has not read yet comes first), of a writer the record still showed writing at this
            # connection's last read and whose commit this connection has not sent (memory(), text_frames).
            mine = memory()
            if caught_up:
                for frame in doing_frames():
                    yield frame
                for x in steps_in(cid) if local and steps else ():
                    stepped[x], news = x.after(stepped.get(x, 0))
                    for step in news:
                        yield {'type': 'step', 'request_id': x.name, 'step': step}
                        last_byte = quiet_since = time.monotonic()
                for frame in text_frames([m for m in mine.values() if writing.get(m['request_id']) == m['by']]):
                    yield frame
                    last_byte = quiet_since = time.monotonic()
            # One database snapshot. For in-memory records, read writers first so a
            # commit between reads is included in this batch and closes its words.
            page = getattr(record, 'stream_page', None)
            if page:
                # A browser lets a tab open only for some seconds after the press, so what opens never waits for a read that
                # stands in line at a busy database.
                reading = asyncio.ensure_future(asyncio.to_thread(page, cursor))
                try:
                    while caught_up and not (await asyncio.wait({reading}, timeout=OPEN_EVERY))[0]:
                        for frame in doing_frames():
                            yield frame
                    stored, batch = await reading
                finally:
                    reading.cancel()
            else:
                stored = await asyncio.to_thread(record.live_parts, True)
                batch = await asyncio.to_thread(record.events_after, cursor)
            # every open request the record showed is in the events read after it (a request and its request.received
            # are one transaction), so once those are sent its words may follow
            writing = {p['request_id']: 'conversation' if p.get('state') == 'received' else 'work' for p in stored}
            if batch:
                for e in await asyncio.to_thread(_filled, record, batch):
                    cursor = e['seq']
                    for frame in closing_drops(e):
                        yield frame
                    committed(e)
                    yield e
                last_byte = quiet_since = time.monotonic()
                if len(batch) == EVENT_PAGE or not page:
                    continue  # drain full pages before words, or recheck non-atomic reads
                # The joined page already includes the live parts as of its last
                # event. Do not immediately poll it again to discover an empty page.
            caught_up = True
            mine_now = {x.request_id for x in live_in(cid)} if local else set()
            parts = []
            for p in stored:
                if not p.get('part') or p['request_id'] in mine_now:
                    continue                   # nothing saved, or this process writes it: its memory is newer
                # the record keeps the conversation's words only before the outcome and the work's only while it runs
                key = ((int(p['generation']), int(p['attempt']))
                       if p.get('generation') is not None and p.get('attempt') is not None else None)
                parts.append({**p, 'by': writing[p['request_id']], 'key': key})
            # words in memory taken before the reads, of a writer the record still shows writing (a connection that
            # starts after a commit or a failure written elsewhere never gets them)
            parts += [m for m in mine.values() if writing.get(m['request_id']) == m['by']]
            for frame in text_frames(parts):
                yield frame
                last_byte = quiet_since = time.monotonic()
            if time.monotonic() - quiet_since >= window:
                yield ev.again(cursor)
                return
            if time.monotonic() - last_byte >= keepalive:
                yield ev.keepalive()
                last_byte = time.monotonic()
            busy = bool(mine) or bool(stored)
            await waiter.wait(poll_active if busy else poll_idle)


# ------------------------------------------------------------------ the state the stream builds (GET .../state)

def initial_state() -> dict:
    return {'cursor': 0, 'requests': {}, 'order': [], 'work': {}, 'approvals': {}, 'receipts': {}, 'outputs': {},
            'notices': [], 'actions': {}}


def apply(state: dict, event: dict) -> dict:
    """One durable event into the state: only when its seq is above the cursor (a second apply changes nothing). The
    same reducer as frontend/src/hud/chat2/requestState.js."""
    if not ev.is_durable(event) or event['seq'] <= state['cursor']:
        return state
    s = {**state, 'cursor': event['seq'], 'requests': dict(state['requests']), 'work': dict(state['work']),
         'approvals': dict(state['approvals']), 'receipts': dict(state['receipts']),
         'outputs': dict(state['outputs']), 'order': list(state['order'])}
    rid, d, t = event.get('request_id'), event.get('data') or {}, event['type']
    req = dict(s['requests'].get(rid) or {}) if rid else None
    if t == 'request.received':
        req.update(id=rid, seq=d.get('request_seq'), message=d.get('message'), origin=d.get('origin'),
                   origin_ref=d.get('origin_ref'), state=req.get('state') or 'received')
        if rid not in s['order']:
            s['order'].append(rid)
    elif t == 'request.outcome':
        req.update(outcome=d.get('outcome'), basis=d.get('basis'), routing=d.get('routing'))
    elif t == 'ack.committed':
        req['ack'] = d.get('text')
    elif t == 'answer.committed':
        req['answer'] = {k: d.get(k) for k in ('kind', 'text', 'written_by', 'work_item_id', 'form', 'control', 'cannot',
                                               'notes', 'links', 'outputs', 'option', 'cost_usd', 'reply_to_seq')}
        req['answer_seq'] = event['seq']
    elif t == 'request.state':
        req.update(state=d.get('state'), failure=d.get('failure'))
    elif t in ('work.created', 'work.state', 'work.planned', 'work.step'):
        wid = d.get('work_item_id')
        w = dict(s['work'].get(wid) or {'id': wid, 'request_id': rid, 'steps': {}})
        if t == 'work.created':
            w.update(kind=d.get('kind'), title=d.get('title'), executor=d.get('executor'),
                     budget_usd=d.get('budget_usd'), state=w.get('state') or 'queued')
            req['work_item_id'] = wid
        elif t == 'work.state':
            w.update({k: d.get(k) for k in ('state', 'stopping', 'reason_code', 'budget_usd', 'executor',
                                            'waiting_on')})
        elif t == 'work.planned':
            w['steps'] = {str(x['n']): dict(x) for x in d.get('steps') or []}
        else:
            step = d.get('step') or {}
            w['steps'] = {**w.get('steps', {}), str(step.get('n')): dict(step)}
        s['work'][wid] = w
    elif t in ('approval.opened', 'approval.decided'):
        aid = d.get('approval_id')
        prior = s['approvals'].get(aid) or {}
        if not (t == 'approval.opened' and (prior.get('closed_reason') or prior.get('state') not in (None, 'pending'))):
            s['approvals'][aid] = {'request_id': rid, **({} if d.get('closed_reason') else prior), **d}
    elif t == 'receipt.recorded':
        s['receipts'][d.get('receipt_id')] = {**d, 'request_id': rid}
    elif t == 'output.added':
        s['outputs'][d.get('output_id')] = {**d, 'request_id': rid}
    elif t in ('action.opened', 'action.changed'):
        cards = {**state['actions'], d.get('action_id'): {**d, 'request_id': rid}}
        asked = {r: n for n, r in enumerate(dict.fromkeys(c['request_id'] for c in cards.values()))}
        # the cards of a message in the order they were asked for, not in the order they were written
        s['actions'] = dict(sorted(cards.items(), key=lambda c: (asked[c[1]['request_id']], c[1].get('place') is None, c[1].get('place') or 0)))
    elif t == 'form.answered':
        req['form_answered_by'] = d.get('by_request_id')
    elif t == 'notice':
        s['notices'] = (state['notices'] + [d])[-20:]
    elif t == 'request.charged':
        req['charge'] = dict(d)                       # the newest stands (a late settle writes a second one)
    elif t == 'lookup.done':
        req['lookups'] = list(req.get('lookups') or []) + [dict(d)]
    if rid and req is not None:
        s['requests'][rid] = req
    return s


def state_of(events: list[dict]) -> dict:
    state = initial_state()
    for e in events:
        state = apply(state, e)
    return state
