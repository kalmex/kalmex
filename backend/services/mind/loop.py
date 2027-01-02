"""Think and act: the AI calls tools as often as it needs, up to 12 rounds; tools of one round run side by side; what the
AI wrote is streamed and kept as it wrote it, but for a line that only announced a look-up: it goes when the answer is there
(`announced`). The same loop answers a message (talk.py) and does a background job
(jobs.py), with any AI company behind services/ai."""
from __future__ import annotations

import asyncio
import logging
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from functools import partial

from services import ai
from services.agent import kinds
from services.ai import catalog, health, pauses, selection
from services.ai.base import BROKEN_CALL
from services.mind import actions, dashes, money, tools, words
from services.mind.flow import Flow
from services.mind.context import fitted, kept_result, plain, short
from services.mind.joint import Joint, circles, follows
from services.usage import meter
from services.usage.tags import usage_tag

logger = logging.getLogger(__name__)
ROUNDS = 12
MAX_TOKENS = 16_000         # one round, thinking included: a document of 3,000 words is about 7,500 tokens
LESS_TOKENS = 8_000         # where the budget has no place for that (Brain.stream), and for a model of this computer
LEAST_LEFT = 1_000          # with less than this left of an answer no further call is made
WHOLE_ANSWER = 48_000       # one answer in all, with its goings on and what it thinks: then it ends and says so
MORE_TOKENS = 32_000        # for a round that had nothing to go on from: its tool call was cut in the middle, or thinking took all of it
GO_ON = ('Your answer was cut here by its length limit. Go on exactly where it stopped, also in the middle of a sentence, a row or a list. Repeat '
         'nothing, do not say that you go on, and bring it to its end. In a block of code that stopped after a whole line, write its next line with its '
         'indentation and do not open the block again.')
# Told in the last round, beside what the tools gave. Without it Gemini 3.8 Flash called one more tool 8 times of 8 although
# none was allowed, and the person got no answer after a minute; with it 8 of 8 answered.
SHORTER = 'Your last try did not come to an end and was thrown away. Answer now, in at most five short sentences.'
NOTHING_RAN = ('Nothing was changed for this message: no tool ran, or it refused. Call the tool that does it now, with what its last result asked for. Only when '
               'it was done earlier in this chat, or no tool does it, say that in one sentence.')
NOT_WRITTEN = ('Nothing was written yet. Call write_draft now with what you know. It needs no address, no customer in the list and no mailbox: the person sees to that on the '
               'draft, and [Client name] stands where a name is open; an amount, a date or a number you were not told stands there the same way, like [amount]. Ask only for what the '
               'text can not be written without.')
LAST = ('This was the last step, no tool can be called any more. Write the answer now from what the tools gave you. Say what you '
        'looked through and what you did not, and what you could not find.')
NAMES = 120                 # who wrote what one tool result holds: every one of a long list of mails
SILENCE = 60.0              # seconds a model may be silent before its first word of a round
MONEY, BUSY = 'quota_exceeded', 'rate_limit'      # the refusals another company's key is asked after, at once
PATIENCE = 15.0             # seconds at most between two tries at a company that is asked too much


class Broken(Exception):
    """The answer could not be made: `code` is the plain line the person sees with "Try again". `cause`: the company's
    error, or the choice that found no model."""

    def __init__(self, code: str, cause=None):
        super().__init__(code)
        self.code, self.cause = code, cause


@dataclass
class Brain:
    """The AI that thinks: the person's choice of model, and the way to its key."""
    choice: selection.Choice
    keys: object                        # keys(provider) -> the business's own key
    workspace_id: str
    person_id: str
    tag: str
    feature: str = 'conversation'
    switched_from: str | None = None
    calls: list = field(default_factory=list)
    before_call: object = None
    out: set = field(default_factory=set)               # models of companies whose account refused this message
    told: set = field(default_factory=set)

    async def stream(self, request: ai.Request, **more):
        """One paid call (`_stream`). What is held for it counts the whole room, which few answers need: where that is too much for the month's
        budget or a job's limit, the call is made with less room and not refused."""
        try:
            async with aclosing(self._stream(request, **more)) as events:
                async for event in events:
                    yield event
            return
        except (money.NoBudget, money.JobLimit):            # before anything was sent
            if request.max_output_tokens != MAX_TOKENS:
                raise
        async with aclosing(self._stream(replace(request, max_output_tokens=LESS_TOKENS), **more)) as events:
            async for event in events:
                yield event

    async def _stream(self, request: ai.Request, *, hold: float | None = None, fees=None, look: float = 0.0):
        """Held, sent, settled at what it cost, also when it is stopped half way. `hold`, `fees`: of a call in which
        the company searches by itself, whose size and price our own count of the request can not see. `look`: what one search of it costs, counted as it comes, so
        a call that is stopped or breaks is booked with what it had looked up."""
        from services.ai.client import _encode, prepare, stream_events
        from services.brain.spend import unseen_parts
        local = self.choice.local
        if local is not None:
            from services.ai import local_models
            size = text_usd = pictures = 0
        else:
            adapter, info = prepare(request, key='size-only')
            body = adapter.build(request, info, stream=True)[2]
            # a picture is billed by its size on the screen, not by its bytes
            words_only, unseen = await asyncio.to_thread(unseen_parts, body)
            pictures = unseen['pictures']
            size = len(_encode(words_only if pictures else body))
            text_usd = money.of_text(request.model, info.provider, words_only if pictures else body, pictures)
        usd, least = (hold or money.bound(request.model, size, room, pictures, money.HELD_BYTES)
                      for room in (request.max_output_tokens, min(request.max_output_tokens, LESS_TOKENS)))
        if self.before_call:
            # what the call before it held is given back first, or a refused call would count against the job's limit
            await asyncio.gather(*(c.settled for c in self.calls if getattr(c, 'settled', None)))
            await self.before_call(usd, least)
        async with money.Call(self.workspace_id, request.model, usd, request.max_output_tokens, self.tag, self.feature,
                              text_usd) as call:
            self.calls.append(call)
            call.fees = fees
            with meter.caller_meters():
                if local is not None:
                    events = local_models.stream(request, ready=local, progress=call.progress)
                else:
                    key = await asyncio.to_thread(self.keys, catalog.model_info(request.model).provider)
                    events = stream_events(request, key=key, progress=call.progress, retry=ai.NO_RETRIES,
                                           http=ai.background_http() if self.feature == 'job' else None)
                try:
                    async for event in events:
                        if event.type == 'done':
                            call.response = event.response
                        elif event.type == 'search':
                            call.looked += look
                        yield event
                finally:
                    await events.aclose()

    def hand_over(self, kind: str) -> bool:
        """The model can not answer now: another one this person may use takes over, when there is one. An account at its
        limit rules out every model of that company, for this message. A call that never left this server says nothing about
        the model, so it stays open to everybody else."""
        if self.choice.local is not None:
            return False
        if kind == MONEY:
            self.out |= {m for m in catalog.default().models if catalog.provider_for(m) == self.choice.provider}
        elif not self.calls or self.calls[-1].progress.sent:
            pauses.mark(self.choice.model)
        other = selection.handover(self.choice, self.out | {c.model for c in self.calls})
        if other.model is None:
            return False
        self.switched_from = self.switched_from or self.choice.model
        self.choice = other
        return True

    def heard(self, kind: str) -> None:
        """The company's last word about the key, kept beside the answer: every screen that shows the AI's state reads it."""
        provider = self.choice.provider
        if self.choice.local is not None or (provider, kind) in self.told or not (kind == 'ok' or health.state_of(kind)):
            return
        self.told.add((provider, kind))
        note = partial(health.clear_if_bad, self.workspace_id, provider) if kind == 'ok' else partial(
            health.note_error, self.workspace_id, provider, kind)
        task = asyncio.create_task(asyncio.to_thread(note))
        _NOTES.add(task)
        task.add_done_callback(_NOTES.discard)


_NOTES: set = set()


ANNOUNCED = 200             # characters: a round that said more before its tools had begun to answer


def announced(say: str) -> bool:
    """Whether these words of a round that went on to its tools only said what comes next. Told by where they stand and their shape,
    never by what they say: before a tool call, one line, short. They are right while the tools run and noise beside the answer, so
    they go as soon as words come after them (Thought.stands); an answer that began before a look-up is longer or has more lines, and
    stays. The AI is told that its short line goes, so what it finds stands whole in the answer (context.INSTRUCTION)."""
    return len(say) <= ANNOUNCED and '\n' not in say


@dataclass
class Thought:
    """What the loop came to: each round's words and tool calls, and the last words."""
    steps: list = field(default_factory=list)       # {'say', 'calls': [{'name','args','result','action','outside'}]}
    say: str = ''
    begun: str = ''                                 # the last words so far, while the AI goes on with an answer its length limit cut

    @property
    def stands(self) -> str:
        """The words of the finished rounds that stay when more words come after them."""
        return '\n\n'.join(say for s in self.steps if (say := s['say'].strip()) and not announced(say))

    @property
    def text(self) -> str:
        """The answer: all of it but what was only announced, and the last words whatever they are."""
        said = [t for t in (*(s['say'].strip() for s in self.steps), self.say.strip()) if t]
        return '\n\n'.join(t for n, t in enumerate(said, 1) if n == len(said) or not announced(t))


def ends_here(text: str) -> str:
    """An answer its length limit cut, with nothing after it, says so."""
    return f"{dashes.short(text).strip()}\n\n{words('answer.cut')}"


async def think(brain: Brain, ctx, system, messages: list, *, on_text=None, on_again=None, on_step=None, on_tools=None, run_tools=None,
                rounds: int = ROUNDS, offered=None, flow: Flow | None = None, thought: Thought | None = None) -> Thought:
    """`on_text(piece)`: the AI's words as they come. `on_again()`: this round starts again, its words so far do not
    stand. `on_tools(names)`: these tools run now, () when they are done. `on_step(thought)` can return a chat
    update for the next round, alongside the tool results.
    `flow`: is told each step (flow.py). `thought`: is filled as it goes, for who wants what there is when a later call fails."""
    offered = tools.offered() if offered is None else offered
    flow = flow or Flow()
    room = most = MAX_TOKENS if brain.choice.local is None else LESS_TOKENS
    messages, thought = list(messages), thought or Thought()
    if on_text:
        on_text = dashes.Stream(on_text)

    def again() -> None:
        """The words of this round do not stand. The finished rounds and the beginning of an answer that goes on do."""
        if on_text:
            on_text.drop()
        if on_again:
            on_again()
            if on_text and thought.begun:
                on_text(('\n\n' if thought.text else '') + thought.begun)
    local_chat = brain.choice.local is not None and brain.feature == 'conversation'
    answer_only = cut = checked = False
    spent = 0                                               # tokens of the answer that is being written
    asked = getattr(ctx, 'question', '')
    if local_chat:
        from services.ai import local_models
        asked = local_models.continued(asked, getattr(ctx, 'before', None) or [])
    for n in range(rounds):
        last = answer_only or n == rounds - 1
        if n == rounds - 1 and not thought.begun:
            messages[-1] = ai.Message.user(*messages[-1].parts, ai.Text(LAST, context=True))
        response, tries, freed = None, 0, False
        while response is None:
            request = ai.Request(
                model=brain.choice.model, effort=brain.choice.effort, system=system, messages=tuple(messages),
                tools=offered, tool_choice='none' if last else 'auto', max_output_tokens=min(room, WHOLE_ANSWER - spent), cache=True,
                stable_cache_ttl='long', user=brain.person_id, thinking_timeout=SILENCE)
            if local_chat:
                request = local_models.for_round(request, ctx, after_tools=bool(thought.steps))
            said, heard, joint, goes_on, circle = False, [], Joint(thought.begun), '', None
            flow.ask(n + 1, brain.choice.model)
            try:
                pending = '\n\n' if on_text and thought.text and not thought.begun else ''
                async with aclosing(brain.stream(request)) as events:
                    async for event in events:
                        if event.type == 'text':
                            flow.heard(event.text)
                            if thought.begun and circle is None:
                                goes_on += plain(event.text)
                                if circle := circles(thought.begun, goes_on):
                                    break                   # what it goes on to write is paid too
                        if event.type == 'text' and on_text:
                            piece = joint(plain(event.text))
                            if not piece or not said and not thought.begun and not piece.strip():
                                continue
                            on_text(pending + piece)
                            heard.append(piece)
                            pending, said = '', True
                        elif event.type == 'done':
                            response = event.response
                if circle:
                    break
                used = 0
                if brain.choice.local is None and response is not None and response.finish_reason == 'length':
                    used = response.usage.output_tokens or request.max_output_tokens
                over = WHOLE_ANSWER - spent - used < LEAST_LEFT
                # of a long answer, and not of a call: the next call goes on behind it
                stays = (follows(thought.begun, plain(response.text) or '', cut=True) if response is not None and response.finish_reason == 'length'
                         and brain.choice.local is None and not last and not over and not response.tool_calls and not response.cut_call else '')
                late = joint.end(cut=bool(stays.strip()))
                if local_chat and said and response is not None and on_again and (''.join(heard) + late).strip() != (plain(response.text) or '').strip():
                    # what stood on the screen was partly the model's thinking (local_adapter._Think): the answer alone comes back
                    late = ''
                    on_text.drop()
                    on_again()
                    if (plain(response.text) or '').strip():
                        on_text(('\n\n' if thought.text else '') + plain(response.text).lstrip())
                if on_text:
                    if late:
                        on_text(late)
                        said = True
                    on_text.end()
            except ai.ProviderError as exc:
                kind, tries = pauses.kind_of(exc), tries + 1
                flow.refused(kind)
                logger.warning('request %s: a call failed (%s), try %d', ctx.request_id, kind, tries)
                if said:
                    again()
                elif on_text:
                    on_text.drop()
                brain.heard(kind)
                if kind in (MONEY, BUSY) and brain.hand_over(kind):
                    continue
                if code := pauses.stop_code(kind):
                    raise Broken(code, exc) from None
                if isinstance(exc, ai.InputTooLongError) or (local_chat and exc.code == 'context_too_small'):
                    if tries == 1 and len(messages) > 3:
                        messages = _newer_half(messages)
                        continue
                    if local_chat:
                        raise Broken('local_incomplete', exc) from None
                if tries >= 3 or not (pauses.is_pause(kind) or isinstance(exc, ai.InvalidResponseError)):
                    if local_chat and pauses.is_pause(kind):
                        raise Broken('local_not_answering', exc) from None
                    raise Broken('too_many' if kind == BUSY else 'not_answering' if pauses.is_pause(kind) else 'failed') from None
                if (brain.choice.local is not None and not freed and isinstance(exc, ai.ProviderTimeoutError)
                        and brain.calls and not brain.calls[-1].progress.answered):
                    # No sign of life in all that time: the model's server may be stuck, and then every further try is
                    # silent too. It is asked once to unload the model and load it again; the next try meets a fresh one.
                    from services.ai import local_models
                    freed = True
                    await local_models.unstick(brain.choice.local)
                elif kind == BUSY:
                    await asyncio.sleep(min(exc.retry_after or 3.0 * tries, PATIENCE))
                elif exc.code == BROKEN_CALL or not brain.hand_over(kind):          # a slip in one call says nothing about the model
                    await asyncio.sleep(tries)
            else:
                if response is None:
                    raise Broken('failed')
                brain.heard('ok')
                if last and response.tool_calls and not (plain(response.text) or '').strip() and not tries:
                    response, tries = None, 1           # it called a tool all the same: asked once more, nothing is run
        if circle:                                          # its last words stand there already: they go, and the answer ends
            logger.info('request %s: an answer went round in a circle and was ended', ctx.request_id)
            again()
            cost = brain.calls[-1].cost if brain.calls else None
            flow.once_more(cost)
            flow.answered(cost, False)
            thought.say, thought.begun = ends_here(thought.begun), ''
            return thought
        if local_chat and response.finish_reason == 'length' and not cut and n < rounds - 1:
            # A small model can write on until its limit. That try is thrown away and it is asked once more, for a short answer.
            cut, answer_only = True, bool(thought.steps)
            messages[-1] = ai.Message.user(*messages[-1].parts, ai.Text(SHORTER, context=True))
            again()
            continue
        if local_chat and (response.finish_reason == 'length' or (last and response.tool_calls)):
            raise Broken('local_incomplete')
        written, calls, full = plain(response.text) or '', response.tool_calls, response.finish_reason == 'length'
        if full and brain.choice.local is None:
            calls = () if response.cut_call else calls      # the company refuses a call without its result, so none of them runs
            spent += used
            if not last and room < min(MORE_TOKENS, WHOLE_ANSWER - spent) and not calls and not stays.strip():
                room = MORE_TOKENS                          # nothing to go on from: the same once more
                flow.once_more(brain.calls[-1].cost if brain.calls else None)
                if said:
                    again()
                continue
            if stays.strip():
                thought.begun += stays
                flow.goes_on(brain.calls[-1].cost if brain.calls else None)
                # its words alone, and those that stand: what a company sends beside them (thinking, signatures) can be cut too, and is refused then
                messages += [ai.Message.assistant(stays), ai.Message.user(ai.Text(GO_ON, context=True))]
                continue
        room, spent, say, thought.begun = most, 0, dashes.short(thought.begun + follows(thought.begun, written)), ''
        if last and response.tool_calls and not say.strip():
            raise Broken('failed')
        flow.answered(brain.calls[-1].cost if brain.calls else None, bool(calls))
        if last or not calls:
            # A progress sentence before a read is not the result of that read.
            if local_chat and not say.strip() and not (ctx.form or ctx.asked):
                # Some local models stop after thinking about a tool result.
                # Ask once for just the answer without executing the tool again.
                if thought.steps and not last:
                    if not checked and local_models.unwritten(asked, say, thought.steps):      # told to write, it only looked: with its tools, it writes
                        checked = True
                        logger.info('request %s: nothing was written and nothing said, asked once more', ctx.request_id)
                        messages[-1] = ai.Message.user(*messages[-1].parts, ai.Text(NOT_WRITTEN, context=True))
                        continue
                    answer_only = True
                    continue
                raise Broken('local_incomplete')
            claimed = local_chat and local_models.unfounded(asked, say, thought.steps)
            unwritten = local_chat and local_models.unwritten(asked, say, thought.steps)
            if claimed or unwritten:
                if not checked and not last:                    # asked once more, before its words stand
                    checked = True
                    logger.info('request %s: %s, asked once more', ctx.request_id, 'nothing was written' if unwritten else 'a change was claimed that no tool made')
                    messages += [response.message, ai.Message.user(ai.Text(NOT_WRITTEN if unwritten else NOTHING_RAN, context=True))]
                    again()
                    continue
                if claimed:
                    say = f"{say}\n\n{tools.words('local.nothing_done')}"
            thought.say = ends_here(say) if full and say.strip() else say
            return thought
        messages.append(response.message)
        if on_tools:
            on_tools([tc.name for tc in response.tool_calls])
        early = None
        if not run_tools and (web := await _for_the_web(brain, ctx, response.tool_calls)):
            thought.steps.append({'say': say, 'calls': [web[1]]})                   # kept before its first word, for an answer stopped there
            early = await on_step(thought) if on_step else None
            if told := await _from_the_web(brain, ctx, *web, on_text, on_again, on_tools, flow, n + 2):
                thought.say = told
                return thought
            thought.steps.pop()
        if run_tools:
            results = await run_tools(say, response.tool_calls)
        else:
            before = sum(len(step['calls']) for step in thought.steps)
            results = await asyncio.gather(*(_call(tc, ctx, brain, flow, before + n) for n, tc in enumerate(response.tool_calls)))
        if on_tools:
            on_tools(())
        thought.steps.append({'say': say, 'calls': [kept for _, kept in results]})
        update = await on_step(thought) if on_step else None
        if local_chat and not update:
            if line := local_models.receipt(ctx, results):
                thought.say = line
                return thought
        parts = [*(r for r, _ in results), *(u for u in (early, update) if u)]
        messages.append(ai.Message.user(*parts))
    return thought


async def _for_the_web(brain, ctx, calls) -> tuple[str, dict] | None:
    """(the model, the kept call) of a message that is one question for the web: the search answers it itself (ask_web.py)."""
    from services.mind import ask_web
    args = plain(dict(calls[0].arguments)) if calls else {}
    if len(calls) != 1 or calls[0].name != 'web_search' or not args.get('answers') or not args.get('query') or kinds.off(ctx, 'read'):
        return None
    name = await ask_web.model(ctx, brain.choice)
    return name and (name, {'name': 'web_search', 'args': {'query': str(args['query'])}, 'result': '{}', 'outside': [tools.words('source.web')]})


async def _from_the_web(brain, ctx, name, step, on_text, on_again, on_tools, flow, n) -> str | None:
    """The answer from the search itself. None: it came to nothing, and the tools run as always."""
    from services.mind import ask_web
    flow.ask(n, name)
    try:
        told = await ask_web.answer(name, brain, ctx, step['args']['query'], step, on_text=on_text, on_tools=on_tools, flow=flow)
    except ai.ProviderError as exc:
        flow.refused(pauses.kind_of(exc))
        brain.heard(pauses.kind_of(exc))
        told = None
    if told is None:
        if on_text:
            on_text.drop()
        if on_again:
            on_again()
        return None
    if on_text:
        on_text.end()
    flow.heard(told)
    flow.answered(brain.calls[-1].cost if brain.calls else None, False)
    brain.heard('ok')
    return dashes.short(told)


async def _call(tc, ctx, brain: Brain, flow: Flow | None = None, place: int | None = None) -> tuple:
    """One tool call: its whole result for this answer, and its short form for the chat. `place`: which call of the answer it is."""
    actions.PLACE.set(place)                                # of this call alone: those side by side each run in their own task
    args, before = plain(dict(tc.arguments)), len(ctx.outside)
    flow = flow or Flow()
    step = flow.tool(tc.name, args)
    with meter.counted() as spent, usage_tag(build=brain.tag, specialist='conversation'):        # what a tool spends belongs to this message or job
        got = await tools.run(tc.name, args, ctx)
    flow.tool_done(step, got, sum(spent.values()), getattr(ctx, 'facts', ()))
    text = fitted(got)
    outside = list(dict.fromkeys(who for who, _ in ctx.outside[before:]))[:NAMES]
    kept = {'name': tc.name, 'args': {k: short(v) if isinstance(v, str) else v for k, v in args.items()},
            **kept_result(text), **({'action': got['action_id']} if isinstance(got, dict) and got.get('action_id') else {}),
            **({'outside': outside} if outside else {})}
    return ai.ToolResult(tc.id, tc.name, text, isinstance(got, dict) and bool(got.get('error'))), kept


def _newer_half(messages: list) -> list:
    """The chat without its older half, cut before a message the person wrote (never between a call and its result)."""
    starts = [i for i, m in enumerate(messages) if m.role == 'user' and not any(isinstance(p, ai.ToolResult) or getattr(p, 'text', '') == GO_ON for p in m.parts)]
    keep = next((i for i in starts if i >= len(messages) // 2), starts[-1])
    return messages[keep:]
