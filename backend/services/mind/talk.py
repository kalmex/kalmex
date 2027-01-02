"""One message of a person: begun once, thought about by the loop, answered once, its cost counted.

The record (services/brain/record.py) holds what must hold in the database: the same message sent twice is one request,
one writer has its lease, one answer is stored. `begin` is the request's own step (it answers the 202), `run` the task
after it. Words reach the screen as the AI writes them; what is stored is the same words, without what was only announced
before a look-up (loop.announced); the steps keep that too."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import defaultdict, deque
from dataclasses import replace
from types import SimpleNamespace

from services import ai, db_retry, saves
from services.ai import catalog, health, selection
from services.brain import events as ev, stream as stream_mod
from services.brain.record import RecordRefused
from services.mind import actions, can, context, facts, flow as flow_mod, inbox, loop, money, opens, places, refused, tools, words

logger = logging.getLogger(__name__)
WHOLE = 420.0               # seconds one answer may take, all its rounds and tools
KEEP_SECONDS = 30.0         # and then the database, to store it: an answer that is there and paid is not lost to a busy moment
SAVE_EVERY, BEAT_EVERY = 0.3, 5.0
A_MINUTE = 30               # messages one person may send in a minute, on one server
_WRITING: dict = {}         # request id -> its writer in this process (Stop finds it here)
_SENT: dict = defaultdict(deque)
_LATER: set = set()


def running(ctx, rows: list) -> list:
    """Intersect the model-visible history with the writers the Stop button can reach."""
    out = []
    for row in reversed(rows):
        rid = str(row['id'])
        writer = _WRITING.get(rid)
        if (row.get('state') == 'received' and row['seq'] < ctx.seq and writer and writer.belongs(ctx)
                and not writer.stopping and not writer.committing):
            number = str(row['seq'])
            ctx.running[number] = rid
            out.append({'id': number, 'question': (row.get('message') or '')[:300],
                        'now': words('running.picture' if draws(writer.ctx) else 'running.works')})
    return out


def draws(ctx) -> bool:
    """Whether this answer's picture is on its way."""
    return bool(ctx) and ctx.drawing is not None and not shows_picture(ctx)


def shows_picture(ctx) -> bool:
    return any(n.get('key') == 'picture' for n in ctx.notes)


async def stop(rid: str, cid: str) -> str:
    """'stopped', 'stopping' (taken, not stored yet) or 'not_here'."""
    writer = _WRITING.get(str(rid))
    if writer is None or str(writer.record.cid) != str(cid) or not writer.stop():
        return 'not_here'
    try:
        await asyncio.wait_for(asyncio.shield(writer.ended.wait()), 3)
        return 'stopped'
    except TimeoutError:
        return 'stopping'


class Writer:
    def __init__(self, record, person_id: str, rid: str, message: str, *, keys, origin='person', origin_ref=None,
                 answers=None, opened=None):
        self.record, self.person, self.rid, self.message = record, str(person_id), str(rid), message
        self.keys, self.origin, self.origin_ref = keys, origin, origin_ref
        self.answers = answers                              # the message whose question this one answers, when it says so
        self.opened = opened                                # what the screen opened in the press that sent it (opens.by_the_screen)
        self.holder, self.lease, self.generation, self.begun = str(uuid.uuid4()), None, 1, {}
        self.started, self.first_word = time.monotonic(), None
        self.shown, self.kept, self.attempt = '', '', 1      # the words on the screen; those of finished rounds; the frame key
        self.dropped = 0
        self.before, self.next_round = 0, False              # how much of `shown` earlier rounds wrote; its first words are still to come
        self.saved, self.open, self.lost = None, True, False
        self.stopping, self.committing, self.task, self.whole = False, False, None, None
        self.ended = asyncio.Event()
        self.brain = self.ctx = self.prepared = self.thought = None
        self.flow = self.steps = None
        self.newer = False

    def belongs(self, ctx) -> bool:
        return (self.person == ctx.person_id and str(self.record.cid) == ctx.conversation_id
                and str(self.record.workspace_id) == ctx.workspace_id)

    # ---------------------------------------------------------------- begin
    async def begin(self) -> dict:
        sent, now = _SENT[self.person], time.monotonic()
        while sent and sent[0][0] < now - 60:
            sent.popleft()
        if all(rid != self.rid for _, rid in sent):         # the same message sent again is not another one
            if len(sent) >= A_MINUTE:
                raise RecordRefused('busy', 'thirty a minute')
            sent.append((now, self.rid))
        for again in (False, True):
            try:
                got = await asyncio.wait_for(asyncio.to_thread(
                    self.record.front_begin, self.rid, self.message, self.origin, self.origin_ref,
                    holder=self.holder, person=self.person), 15)
                break
            except RecordRefused as exc:
                if exc.code != 'retry' or again:
                    await self._give_up()
                    raise
            except (TimeoutError, asyncio.CancelledError):
                await asyncio.shield(self._give_up())
                raise
        self.begun, self.lease, self.generation = got, got.get('lease'), int(got.get('generation') or 1)
        return got

    async def _give_up(self) -> None:
        """Nobody writes under this begin: when it was stored and only its reply was lost, the next send takes it at once."""
        await saves.note(f'request {self.rid}: its begin is given up', self.record.front_release, self.rid, self.holder)

    # ---------------------------------------------------------------- the one task
    async def run(self) -> None:
        if self.begun.get('writer') != 'yours':
            return
        _WRITING[self.rid] = self
        self.steps = stream_mod.steps_start(self.rid, str(self.record.cid))
        self.flow = flow_mod.Flow(lambda step: self.steps.step(flow_mod.shown(step)))
        beside = [asyncio.create_task(self._beats()), asyncio.create_task(self._saves())]
        code = 'failed'
        try:
            self.task = asyncio.create_task(self._answer())
            async with asyncio.timeout(WHOLE) as self.whole:
                await self.task
            code = None
        except asyncio.CancelledError:
            if self.lost:
                return
            if not self.stopping or asyncio.current_task().cancelling():
                raise
            half = words('picture.stopped', company=self.ctx.half_made) if self.ctx and self.ctx.half_made else ''
            code = None if await self._commit('\n\n'.join(t for t in (self.shown.strip(), half) if t) or words('stopped'), stopped=True) else 'failed'
        except TimeoutError:
            code = await self._with_what_is_there('not_answering')
        except (loop.Broken, money.NoBudget) as exc:
            code = await self._with_what_is_there(await self._refused(exc))
        except money.NotCounted:
            code = await self._with_what_is_there('usage_unavailable')
        except Exception as exc:  # noqa: BLE001 - one plain line and "Try again"
            logger.warning('request %s broke (%s)', self.rid, type(exc).__name__, exc_info=True)
            code = await self._with_what_is_there('failed')
        finally:
            self.open = False
            for t in beside:
                t.cancel()
            _WRITING.pop(self.rid, None)
            await asyncio.shield(self._end(code))
            self.ended.set()

    async def _with_what_is_there(self, code: str | None) -> str | None:
        """A picture that was made and paid is the answer, whatever broke after it; so is a long answer that could not go on after its
        length limit. The code of a failed answer, or None."""
        if code and self.thought and self.thought.begun and self.shown.strip() and await self._commit(loop.ends_here(self.shown)):
            return None
        if code and self.ctx and any(n.get('key') == 'picture' for n in self.ctx.notes) and await self._commit(self.shown.strip() or words('picture.here')):
            return None
        return code

    async def _refused(self, exc: loop.Broken | money.NoBudget) -> str | None:
        """What the person reads now: the reason of an added part, else Core's own. The code of a failed answer, or None."""
        paid = any(c.cost for c in self.brain.calls) if self.brain else False
        if why := await refused.reason(self.record.workspace_id, exc, paid=paid):
            usage, line = why.usage, '\n\n'.join(t for t in (self.shown.strip(), why.line) if t)
        elif isinstance(exc, money.NoBudget):
            usage, line = True, words('month_budget')
        else:
            return exc.code
        if usage:
            self.ctx.button('usage')
        return None if await self._commit(line) else 'failed'

    def stop(self) -> bool:
        if self.stopping:
            return True
        if self.task is None or self.task.done() or self.committing:
            return False
        self.stopping = True
        self.task.cancel()
        return True

    async def _answer(self) -> None:
        self.ctx = context.Ctx(str(self.record.workspace_id), self.person, str(self.record.cid), turn_id=self.rid,
                               client=self.record.client, question=self.message, request_id=self.rid)
        live = stream_mod.live_start(self.rid, str(self.record.cid))
        self.ctx.on_open, self.ctx.on_draw, self.ctx.keys = live.opens, live.draws, self.keys
        for writer in _WRITING.values():
            if writer is not self and writer.belongs(self.ctx):
                writer.newer = True
        self.flow.end(self.flow.begin('asked'))
        if self.opened and (text := await opens.by_the_screen(self.ctx, self.message, self.opened)):
            if not await self._commit(text):                # the tab is open already: nothing to read, to think about or to pay
                raise loop.Broken('failed')
            return
        if self.origin == 'person' and (page := places.closes(self.message)) is not None:
            if not await self._commit(opens.closed(self.ctx, page)):       # the screen does it: nothing to think about or to pay
                raise loop.Broken('failed')
            return
        if self.origin == 'person' and len(self.message.split()) <= 9 and tools.asks_news(self.message) == 'itself':
            if not await self._commit(await asyncio.to_thread(tools.news_text, self.ctx)):     # its own news: no model tells them from memory
                raise loop.Broken('failed')
            return
        if (self.origin == 'person' and can.asks_google_search(self.message)
                and await asyncio.to_thread(can.google_alone, self.ctx.workspace_id)):
            # Google's rules, in Kalmex's own words: a model told them as if Kalmex could not do it
            ctx = self.ctx
            ctx.link(can.GOOGLE_TERMS, "Google's terms for its search")
            if not await self._commit(words('search.google.why')):
                raise loop.Broken('failed')
            return
        if self.origin == 'person' and places.asks_list(self.message):
            if not await self._commit(opens.everything(self.ctx)):
                raise loop.Broken('failed')
            return
        given = self.flow.begin('given')
        choice, inputs = await asyncio.gather(asyncio.to_thread(self._choose), context.read(self.record, self.ctx))
        if choice.model is None:
            raise loop.Broken('no_model', choice)
        self.ctx.thinks_with = choice.provider or ''
        sees = choice.local.sees if choice.local is not None else catalog.model_info(choice.model).image_input
        self.prepared = await context.build(self.record, self.ctx, sees=sees, inputs=inputs)
        self.flow.zone = self.ctx.timezone
        self.flow.end(given, given=flow_mod.given(self.ctx, self.prepared, loop.tools.offered()))
        self._asked_before()
        # a message that fails has no answer to say which facts it held
        await saves.note(f'request {self.rid}: its facts', self._link, facts.quoted(
            self.ctx.facts, self.message))
        await self._close_question()
        local = self.ctx.thinks_with == 'local'
        if local and self.origin == 'person' and (text := opens.way(self.ctx, self.message)):
            if not await self._commit(text):
                raise loop.Broken('failed')
            return
        if self.origin == 'person' and (told := await inbox.answer(self.ctx, self.message, self._look)):
            self.thought = loop.Thought(steps=[{'say': '', 'calls': told[1]}] if told[1] else [], say=told[0])
            if not await self._commit(told[0]):             # the mailbox's own facts: no model counts them or guesses which is the last
                raise loop.Broken('failed')
            return
        self.brain = loop.Brain(choice, self.keys, str(self.record.workspace_id), self.person, f'turn:{self.rid}')
        self.thought = loop.Thought()
        await loop.think(self.brain, self.ctx, self.prepared.system, self.prepared.messages,
                         on_text=self._words, on_again=self._again, on_step=self._step,
                         on_tools=stream_mod.live_start(self.rid, str(self.record.cid)).does, flow=self.flow, thought=self.thought)
        if local:
            self.thought.say = opens.kept_word(self.ctx, self.thought.say, [t.name for t in loop.tools.offered()])
        text = self.thought.text
        if not text:
            text = (self.ctx.form['fields'][0]['label'] if self.ctx.form else
                    words('card_only') if self.ctx.asked else words('picture.here') if self.ctx.drawing else '')
        if not text:
            raise loop.Broken('failed')
        inbox.named(self.ctx, text)
        if not await self._commit(text):
            raise loop.Broken('failed')

    async def _look(self, args: dict, reads: list) -> list:
        """One search_mail of Kalmex's own, kept and shown in the steps like one the AI asked for. Its mails."""
        call = ai.ToolCall(f'own-{len(reads)}', 'search_mail', args)
        result, kept = await loop._call(call, self.ctx, SimpleNamespace(tag=f'turn:{self.rid}'), self.flow, len(reads))
        reads.append(kept)
        return inbox.from_result(result)

    def _choose(self) -> selection.Choice:
        from services.ai import local_models

        def read(kind, chat, models):
            return self.record.model_choice_inputs(kind, chat, models, person=self.person)

        def local(inputs):
            return local_models.chat_choice(str(self.record.workspace_id), self.person, inputs)
        own = local_models.self_hosted()
        choice = selection.resolve('conversation', chat=str(self.record.cid), read=read, local=local if own else None)
        if not any(why == 'no_key' for _, _, why in choice.dropped):
            return choice
        # the database leaves a key out while its company refuses it: then the key is there, and the refusal is the reason
        refused = {p: said for p, said in health.read(str(self.record.workspace_id)).items() if said in health.KINDS.values()}
        return replace(choice, dropped=tuple(
            (layer, model, refused.get(catalog.provider_for(model), why) if why == 'no_key' else why)
            for layer, model, why in choice.dropped))

    def _asked_before(self) -> None:
        """A message answered again (its server stopped) finds the actions it already asked for."""
        from services.agent.gate import content_hash
        for row in self.ctx.actions.values():
            if str(row.get('turn_id')) == self.rid:
                payload = row['payload']
                done = asyncio.get_running_loop().create_future()
                done.set_result(actions.brief(row))
                self.ctx.asked[content_hash(payload['tool'], payload['content'])] = done

    async def _close_question(self) -> None:
        """A question asked before is closed by the person's next message, tapped or typed."""
        # the last thing Kalmex said: a message that failed since got no word of it, so it is passed over
        last = next((r for r in reversed(self.prepared.rows) if r.get('answer')), {})
        asked = self.answers or (str(last['id']) if (last.get('answer') or {}).get('form') else None)
        if asked:
            await saves.note(f'request {self.rid}: the question it answers', lambda: self.record.client.rpc(
                'kalmex_mind_answered', {'p_user': str(self.record.workspace_id), 'p_question': asked,
                                         'p_request': self.rid}).execute())
            stream_mod.wake(str(self.record.cid))

    # ---------------------------------------------------------------- the words on the screen
    def _words(self, piece: str) -> None:
        if self.first_word is None:
            self.first_word = int((time.monotonic() - self.started) * 1000)
        if self.next_round:
            self.next_round = False
            stands = self.thought.stands if self.thought else self.kept
            # What was only announced makes room for the first words after it, in one step: a new key begins with them, so the
            # screen draws them where the old line stood. The record takes three keys for a request (kalmex_request_live); on the
            # last one an announcement stays until the answer is stored.
            if stands != self.kept and self.attempt < 3:
                self.attempt, self.shown, piece = self.attempt + 1, '', (stands + piece if stands else piece.lstrip())
                self.before = len(stands)
        if self.open and self.attempt <= 3:
            stream_mod.live_start(self.rid, str(self.record.cid)).add(piece, 'answer', key=(self.generation, self.attempt))
        self.shown += piece

    def _again(self) -> None:
        """The words of this round do not stand: the finished rounds' words are shown again under a new key."""
        stream_mod.live_start(self.rid, str(self.record.cid)).drop((self.generation, self.attempt))
        self.dropped, self.attempt = self.attempt, self.attempt + 1
        back, self.shown, self.next_round = self.kept, '', False
        if back:
            self._words(back)
        self.before, self.next_round = len(back), True

    async def _step(self, thought) -> ai.Text | None:
        self.kept, self.thought = self.shown, thought       # a stopped answer keeps the rounds it finished
        self.before, self.next_round = len(self.kept), True
        if not self.newer or not self.ctx.seq:
            return None
        if self.ctx.thinks_with == 'local' or shows_picture(self.ctx):
            # A later message can still change work that goes on. A picture that is made is done, and a small model answers the
            # later message here as well: "wow" got a reply under the picture and one of its own
            return None
        self.newer = False
        try:
            rows = await asyncio.to_thread(self.record.chat_rows, after_seq=self.ctx.seq)
        except RecordRefused:
            # A missed refresh must not discard the answer or the results already paid for.
            self.newer = True
            logger.warning('request %s: later chat messages unavailable', self.rid)
            return None
        if rows:
            self.ctx.seq = rows[-1]['seq']
        later = [context.typed(r['message'], rows)[:1000] for r in rows
                 if str(r.get('author_id')) == self.person and r.get('origin') != 'schedule' and r.get('message')]
        if later:
            return ai.Text('These later messages have their own replies. Use only context relevant to the original '
                           'question, leaving any new tasks to those replies. ' + context.fitted(later), context=True)
        return None

    async def _saves(self) -> None:
        """The words so far go to the record too, for a screen that reads through another server."""
        while self.open:
            await asyncio.sleep(SAVE_EVERY)
            now = (self.shown, self.attempt)
            if not self.open or not now[0] or now == self.saved or now[1] > 3:
                continue
            try:
                if self.dropped:
                    await asyncio.to_thread(self.record.live, self.rid, 'answer', '', 'conversation', lease=self.lease,
                                            attempt=self.dropped)
                    self.dropped = 0
                await asyncio.to_thread(self.record.live, self.rid, 'answer', now[0], 'conversation', lease=self.lease,
                                        attempt=now[1])
                self.saved = now
            except RecordRefused as exc:
                self._lease(exc)
            except Exception:  # noqa: BLE001 - the next save holds the whole text again
                pass

    async def _beats(self) -> None:
        """Until the answer is stored: a request whose writer is quiet is given to another one, which pays the AI again."""
        while not self.lost:
            await asyncio.sleep(BEAT_EVERY)
            try:
                await asyncio.to_thread(self.record.beat, self.rid, self.lease)
            except RecordRefused as exc:
                if not self.committing:                     # then storing it finds that out itself
                    self._lease(exc)
            except Exception:  # noqa: BLE001 - the lease lives six beats
                pass

    def _lease(self, exc: RecordRefused) -> None:
        if exc.hint == 'lease':          # another server writes this request now: nothing more from here
            self.lost, self.open = True, False
            if self.task is not None:
                self.task.cancel()

    # ---------------------------------------------------------------- the one answer
    async def _commit(self, text: str, *, stopped: bool = False) -> bool:
        """The answer is made and paid. All that storing it asks of the database has one end, and until then it is asked again when the database
        is away or busy (services/db_retry.py); what the database refuses is refused."""
        self.flow.committed(stopped=stopped)
        self.committing, self.open = True, False
        if asyncio.current_task() is self.task and not self.whole.expired():
            self.whole.reschedule(None)                     # the AI is done
        with db_retry.within(KEEP_SECONDS):
            return await self._store(text, stopped)

    async def _store(self, text: str, stopped: bool) -> bool:
        ctx, thought = self.ctx, self.thought
        if ctx is None:
            ctx = context.Ctx(str(self.record.workspace_id), self.person, str(self.record.cid), client=self.record.client)
        steps = thought.steps if thought else []
        form = ctx.form if not stopped else None
        # a question stands beside every earlier one: the person may answer any of them, or none
        notes = [*ctx.notes, *([{'key': 'stopped'}] if stopped else []), *([{'new_request': True}] if form else [])]
        said = text + ' ' + str([c['args'] for s in steps for c in s['calls']])
        used = list(dict.fromkeys([*facts.used(ctx.facts, said), *facts.quoted(ctx.facts, self.message)]))
        links, say = ctx.sources[:30], thought.say if thought else ''
        if stopped and steps:
            # History replays the earlier rounds separately. Only the interrupted round belongs after them.
            say = self.shown[self.before:].strip() or words('stopped')
        if gone := await facts.erased(self.record.client, self.record.workspace_id, self.person, ctx.facts, used):
            text, notes, steps, links, say, form = facts.without([text, notes, steps, links, say, form], gone)
        routing = {'reason': 'fallback' if self.brain and self.brain.switched_from else 'conversation_fixed',
                   'conversation': f'{self.brain.choice.model}@{self.brain.choice.effort}' if self.brain else None,
                   'fallback_from': self.brain.switched_from if self.brain else None, 'retries': 0, 'tainted': False,
                   'outside': bool(ctx.outside), 'public': False,
                   **({'chosen': self.brain.choice.chosen} if self.brain and self.brain.choice.chosen else {}),
                   **({'dropped': self.brain.choice.dropped_list()} if self.brain and self.brain.choice.dropped else {}),
                   **({'first_word_ms': self.first_word} if self.first_word is not None else {}),
                   'model_sources': {'request': [], 'fact': used}}
        if self.prepared:
            routing['context'] = {'used_tokens': self.prepared.tokens, 'budget_tokens': context.CHAT_TOKENS,
                                  'percent': min(100, self.prepared.tokens * 100 // context.CHAT_TOKENS)}
        body = {'outcome': 'ask' if form else 'answer', 'basis': 'chat', 'routing': routing,
                'timing': {'committed': int((time.monotonic() - self.started) * 1000), 'rounds': len(steps) + 1},
                'answer': {'text': text, 'notes': notes, 'links': links, **({'form': form} if form else {})}}
        if steps:
            with db_retry.within(KEEP_SECONDS / 3):         # a note beside it: the answer needs the rest of the time
                await saves.note(f'request {self.rid}: its reads', self._keep, 'mind', {'steps': steps, 'say': say})
        for again in (False, True):
            try:
                await asyncio.to_thread(self.record.outcome, self.rid, body, lease=self.lease)
                return True
            except RecordRefused as exc:
                self._lease(exc)
                if exc.code in ('one_answer', 'state') or self.lost:
                    return True                                   # the stored answer stands
                if again or exc.code != 'retry':
                    saves.told(f'request {self.rid}: its answer', exc)
                    return False
        return False

    def _link(self, ids: list) -> None:
        if ids:
            self.record.client.rpc('kalmex_mind_used', {'p_user': str(self.record.workspace_id), 'p_request': self.rid,
                                                        'p_facts': ids}).execute()

    def _keep(self, part: str, content: dict) -> None:
        flow_mod.keep(self.record.client, self.record.workspace_id, self.rid, part, content)

    async def _end(self, code: str | None) -> None:
        """Whatever happened: a request without an answer is failed, its cost is said, its lease ends."""
        if code is not None:
            self.flow.close('failed', code)
        if not self.lost and code is not None:
            await saves.note(f'request {self.rid}: its failure', self.record.fail, self.rid,
                             {'code': code, 'plain_key': code if code != 'usage_unavailable' else 'failed'}, lease=self.lease)
        stream_mod.live_end(self.rid)
        stream_mod.wake(str(self.record.cid))
        later = asyncio.create_task(self._after(answered=code is None and not self.stopping))
        _LATER.add(later)
        later.add_done_callback(_LATER.discard)

    async def _after(self, *, answered: bool) -> None:
        """Beside the finished answer: the price mark once the calls are settled, then a summary of a long chat."""
        calls = self.brain.calls if self.brain else []
        if not self.lost:
            await saves.note(f'request {self.rid}: its steps', self._keep, flow_mod.PART, {
                **self.flow.record(), 'instruction': flow_mod.fingerprint(context.INSTRUCTION)})
        stream_mod.steps_end(self.steps)
        try:
            await asyncio.gather(*(c.settled for c in calls if getattr(c, 'settled', None)))
            if calls and not self.lost:
                from services.registry import reads
                got = await asyncio.to_thread(reads.charge, self.record.client, str(self.record.workspace_id), self.rid)
                if got:
                    await asyncio.to_thread(self.record.note, self.rid, self.lease, 'request.charged',
                                            ev.request_charged(**got))
                    stream_mod.wake(str(self.record.cid))
        except Exception as exc:  # noqa: BLE001 - the ledger holds the cost; only its mark is missing
            saves.told(f'request {self.rid}: its price mark', exc)
        finally:
            await saves.note(f'request {self.rid}: its lease', self.record.release_writer, self.rid, self.lease)
        if answered and self.prepared and (old := context.older_part(self.prepared)) and self.brain.choice.local is None:
            await self._summarise(old)

    async def _summarise(self, rows: list) -> None:
        kept = await asyncio.to_thread(context._steps, self.record.client, self.ctx.workspace_id, self.ctx.conversation_id)
        earlier, _ = await context._older(self.record.client, self.ctx.workspace_id, [], kept)
        request = context.summary_request(self.brain.choice.model, self.brain.choice.effort, earlier.get('text') or '', rows)
        read = [*((earlier.get('outside') or ([] if 'outside' in earlier else [words('source.answer')])) if earlier else []),
                *context.read_in(rows, kept)]
        try:
            async for event in self.brain.stream(request):
                # one that was cut at its limit still holds the most of it, and is not paid for again
                if event.type == 'done' and event.response.finish_reason in ('stop', 'length') and event.response.text.strip():
                    await asyncio.to_thread(self._keep, 'mind_summary', {
                        'text': context.plain(event.response.text), 'upto': int(rows[-1]['seq']),
                        'outside': list(dict.fromkeys(read))[:10],
                        'of': [*(earlier.get('of') or []), *(str(r['id']) for r in rows)]})
        except (ai.ProviderError, money.NoBudget, money.NotCounted) as exc:
            logger.info('the summary of a chat was not made (%s)', type(exc).__name__)


async def press_draft(record, person_id: str, rid: str, draft_id: str, do: str, text: str | None, to: str | None = None, subject: str | None = None,
                      filled: dict | None = None, sender: str | None = None) -> dict:
    """The person's own press under a draft: the draft as it stands on their screen, with the sender, the receiver, the name and what they put into its other open
    places (`filled`: by the words of the place), on its card."""
    from services.mind import mail, open_places
    asked = await asyncio.to_thread(record.request, rid)
    if asked is None:
        return {'error': 'This message is not there any more.'}
    ctx = context.Ctx(str(record.workspace_id), str(person_id), str(record.cid), turn_id=rid, client=record.client,
                      question=asked['message'], request_id=rid)
    await context.build(record, ctx, sees=False)
    if to:
        ctx.person_words.append(to)
    ctx.own_text = bool(text)
    ctx.filled = {name: value for place, value in (filled or {}).items() if (name := open_places.name(place)) and value.strip()}
    if change := {k: v for k, v in (('text', text), ('to', to and [to]), ('subject', subject), ('from', sender)) if v}:
        changed = await mail.change_draft({'draft_id': draft_id, **change}, ctx)
        if 'error' in changed:
            return changed
        if do == 'keep':                                    # nothing is asked: what they typed is the draft from now on
            return {'kept': changed['revision']}
        await actions.draft_changed(ctx, draft_id, but=do + '_draft')
    return {} if do == 'keep' else await {'save': mail.save_draft, 'send': mail.send_draft}[do]({'draft_id': draft_id}, ctx)


def start(writer: Writer) -> None:
    """The task of a begun message, to its end, whatever becomes of the request that started it."""
    async def go():
        with db_retry.caller('writer'):
            await writer.run()
    task = asyncio.create_task(go())
    _LATER.add(task)
    task.add_done_callback(_LATER.discard)
