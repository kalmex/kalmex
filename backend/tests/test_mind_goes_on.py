"""An answer its length limit cut is no whole answer: the AI goes on where it stopped and the person sees one text; a tool call or an answer
that did not fit is asked once more with more room; what can not go on says so (services/mind/loop.py)."""
import ast
import asyncio
import dataclasses
import json
import random
from functools import partial
from types import SimpleNamespace

import pytest
import yaml

from services import ai
from services.ai.client import adapter_for
from services.mind import context, flow as flow_mod, loop, money, talk, words
from services.mind.joint import LEAST

MODELS = {'anthropic': 'claude-opus-5-6', 'openai': 'gpt-6.2-sol', 'google': 'gemini-3.8-flash'}
ONE, TWO, THREE = 'The first half of a long answer ends in the mid', 'dle of a word, and here is the seco', 'nd half.'


def cut_up(text, pieces):
    """Two pieces, or as many as it takes of 20 letters each."""
    return [text[:7], text[7:]] if pieces == 7 else [text[n:n + 20] for n in range(0, len(text), 20)]


def stream_of(company, text='', call=None, cut=False, thinking=True, pieces=7):
    """What the company streams: its thinking, words, and a tool call as [name, its arguments as text] which the limit may have cut."""
    if company == 'anthropic':
        blocks = [({'type': 'thinking', 'thinking': ''}, [{'type': 'thinking_delta', 'thinking': 'Hm.'}])] if thinking else []
        blocks += [({'type': 'text', 'text': ''}, [{'type': 'text_delta', 'text': x} for x in cut_up(text, pieces)])] if text else []
        blocks += [({'type': 'tool_use', 'id': 'c1', 'name': call[0], 'input': {}}, [{'type': 'input_json_delta', 'partial_json': call[1]}])] if call else []
        yield {'type': 'message_start', 'message': {'id': 'm', 'model': 'x', 'usage': {'input_tokens': 5}}}
        for n, (block, deltas) in enumerate(blocks):
            yield {'type': 'content_block_start', 'index': n, 'content_block': block}
            yield from ({'type': 'content_block_delta', 'index': n, 'delta': d} for d in deltas)
            yield {'type': 'content_block_stop', 'index': n}
        yield {'type': 'message_delta', 'delta': {'stop_reason': 'max_tokens' if cut else 'tool_use' if call else 'end_turn'}, 'usage': {'output_tokens': 9}}
        yield {'type': 'message_stop'}
    elif company == 'openai':
        for piece in cut_up(text, pieces) if text else ():
            yield {'type': 'response.output_text.delta', 'delta': piece}
        status = 'incomplete' if cut else 'completed'
        items = [{'type': 'reasoning', 'id': 'r1', 'encrypted_content': 'sealed'}] if thinking else []
        items += [{'type': 'message', 'id': 'm1', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]}] if text else []
        items += [{'type': 'function_call', 'call_id': 'c1', 'name': call[0], 'arguments': call[1], 'status': status}] if call else []
        yield {'type': f'response.{status}', 'response': {'id': 'r', 'status': status, 'output': items, 'usage': {},
                                                         'incomplete_details': {'reason': 'max_output_tokens'} if cut else None}}
    else:
        parts = [{'text': 'Hm.', 'thought': True}] if thinking else []
        *first, last = cut_up(text, pieces) if text else [None]
        for piece in first:
            yield {'responseId': 'r', 'candidates': [{'content': {'parts': [{'text': piece}]}}]}
        parts += [{'text': last}] if text else []
        parts += [{'functionCall': {'name': call[0], 'args': json.loads(call[1])}, 'thoughtSignature': 's'}] if call and not cut else []      # it sends no half call
        yield {'responseId': 'r', 'candidates': [{'content': {'parts': parts}, 'finishReason': 'MAX_TOKENS' if cut else 'STOP'}]}


class Company:
    """An AI company behind its own adapter: each call takes the next answer, or breaks; every request is written out as it would be sent."""

    def __init__(self, name, *answers):
        self.name, self.answers, self.asked, self.sent, self.calls = name, list(answers), [], [], []
        self.choice = SimpleNamespace(local=None, model=MODELS[name], effort='low', provider=name)
        self.feature, self.person_id, self.adapter = 'conversation', 'p', adapter_for(name, key='k')

    async def stream(self, request):
        from services.ai import catalog
        self.asked.append(request)
        info, answer = catalog.model_info(request.model), self.answers.pop(0)
        answer = answer(request) if callable(answer) else answer
        self.sent.append(self.adapter.build(request, info, stream=True)[2])
        broken = answer.pop('broken', None)
        state = self.adapter.stream_state(request, info)
        for event in stream_of(self.name, **answer):
            for piece in state.feed(event.get('type', ''), json.dumps(event)):
                self.streamed(len(piece.text or ''))
                yield piece
        if broken:
            raise broken
        response = state.result()
        yield ai.StreamEvent('done', response=dataclasses.replace(response, usage=ai.Usage(output_tokens=self.used(request))))

    used, streamed = staticmethod(lambda request: 100), staticmethod(lambda letters: None)       # the tokens it says it wrote; the letters that were taken

    def heard(self, _kind):
        pass

    def hand_over(self, _kind):
        return False


class Record:
    workspace_id, cid, client = 'space', 'chat', None


def think(company, rounds=6, tools=('write',)):
    """The loop with the chat's own screen: (what it came to, the words on the screen after each piece, the tools that ran, its steps)."""
    screen = talk.Writer(Record(), 'person', 'r', 'Tell me all of it', keys=None)
    screen.ctx, screen.open, screen.thought = SimpleNamespace(seq=0), False, loop.Thought()
    seen, ran, flow = [], [], flow_mod.Flow()

    def on_text(piece):
        screen._words(piece)
        seen.append(screen.shown)

    async def run_tools(_say, calls):
        ran.extend((c.name, context.plain(dict(c.arguments))) for c in calls)
        return [(ai.ToolResult(c.id, c.name, '{"done": true}'), {'name': c.name, 'args': {}, 'result': '{}'}) for c in calls]
    ctx = SimpleNamespace(request_id='r', form=None, asked=None)
    offered = tuple(ai.Tool(name, 'x', {'type': 'object', 'properties': {}}) for name in tools)
    try:
        asyncio.run(loop.think(company, ctx, (), [ai.Message.user('Tell me all of it')], on_text=on_text, on_again=screen._again, on_step=screen._step,
                               rounds=rounds, offered=offered, run_tools=run_tools, flow=flow, thought=screen.thought))
    finally:
        think.screen = screen
    return screen.thought, seen, ran, flow


@pytest.fixture(params=MODELS)
def company(request):
    return request.param


def test_a_cut_answer_goes_on_and_is_one_text(company):
    made = Company(company, {'text': ONE, 'cut': True}, {'text': TWO, 'cut': True}, {'text': THREE})
    thought, seen, ran, flow = think(made)
    whole = ONE + TWO + THREE
    assert thought.text == whole and seen[-1] == whole and not ran and not thought.begun
    assert all(whole.startswith(now) for now in seen), 'the words on the screen only grow'
    # what goes back to the company is the words alone: half a thought, or a thought without its signature, would be refused
    for body in made.sent[1:]:
        assert 'Hm.' not in json.dumps(body) and 'sealed' not in json.dumps(body) and ONE in json.dumps(body)
    last = made.asked[1].messages[-2:]
    assert [m.role for m in last] == ['assistant', 'user'] and last[1].parts[0].text == loop.GO_ON and last[1].parts[0].context
    flow.committed()
    assert flow_mod._words(flow.kept['wrote'], thought.text)['state'] == 'same', 'the steps know it as the words the AI wrote'


MENU = '''class Shop:
    def __init__(self):
        self.items = {}

    def read(self, rows):
        for row in rows:
            self.items[row["sku"]] = {
                "name": row["name"],
                "amount": int(row["amount"]),
            }

    # ---------- menu
    def menu(self):
        print("1. Add item")
        print("2. Remove item")
        if not self.items:
            print("Empty.")
'''
CHECKS = '''services:
  shop:
    image: shop
    healthcheck:
      interval: 30s
      timeout: 5s
      test:
        - CMD
        - true
'''
STOCK = json.dumps({'items': [{'sku': n, 'name': f'Tile {n}', 'tags': ['floor', '```', 'wall']} for n in range(4)]}, indent=4) + '\n'
CODE = {'python': (MENU, ast.parse), 'yaml': (CHECKS, yaml.safe_load), 'json': (STOCK, json.loads)}


def coder(whole, ends, opens_again):
    """A model that writes `whole`, cut where its pieces end. It sees only the messages it is given: it goes on behind the last of its own words."""
    def answer(request, end):
        stands = ''.join(context.plain(p.text) for m in request.messages if m.role == 'assistant' for p in m.parts)
        assert whole.startswith(stands)
        end, start = max(end, whole.find('\n', len(stands)) + 1 + LEAST), len(stands)   # a limit leaves room for more than a line
        again, block = '', whole.index('```')
        if opens_again and block < start < whole.rindex('```'):                # the block, and the line it stands in from its start
            start = stands.rfind('\n') + 1
            again = whole[block:whole.index('\n', block) + 1] if start > block else ''
        return {'text': again + whole[start:end], 'cut': end < len(whole)}
    return [partial(answer, end=end) for end in (*ends, len(whole))]


def runs(company, name, ends, opens_again):
    """The answer made of these pieces is the whole one: stored, on the screen after each piece, in the steps; and its code can be read."""
    code, read = CODE[name]
    whole = f'Here it is:\n\n```{name}\n{code}```\n\nThat is all of it.'
    thought, seen, _, flow = think(Company(company, *coder(whole, [whole.index(end) + len(end) if isinstance(end, str) else end for end in ends], opens_again)))
    assert thought.text == whole == seen[-1], (name, ends, opens_again)
    assert all(whole.startswith(now) for now in seen), 'nothing was shown and taken back'
    flow.committed()
    assert flow_mod._words(flow.kept['wrote'], whole)['state'] == 'same', 'the steps know it as the words the AI wrote'
    assert read(thought.text.partition(f'```{name}\n')[2].partition('```\n\nThat')[0])


@pytest.mark.parametrize('opens_again', [True, False], ids=['opens it again', 'goes on'])
@pytest.mark.parametrize('name, end', [
    ('python', 'print("1. Add item")'), ('python', '        if not self.items:\n            '), ('python', '\n    #'), ('python', 'self.items[row["sku"]'),
    ('yaml', 'interval: 30s'), ('yaml', '      timeout: 5s'), ('yaml', 'test:\n        '), ('json', '"sku": 2'), ('json', '        },\n        ')])
def test_code_that_was_cut_runs(company, name, end, opens_again):
    """Seen with Claude Sonnet 5.5: two lines on one, an indentation twice, a sign twice; and once, rightly, a line that went on."""
    runs(company, name, [end], opens_again)


def test_code_runs_wherever_it_is_cut(company):
    some = random.Random(company)
    for _ in range(60):
        name = some.choice(list(CODE))
        block = len('Here it is:\n\n')
        # not in the first letters of the block: so few that come again can be an accident
        places = [n for n in range(1, block + len(f'```{name}\n') + len(CODE[name][0]) + 20) if not 0 < n - block < 3]
        runs(company, name, sorted(some.sample(places, some.randint(1, 3))), some.random() < 0.6)


def test_the_model_gets_back_what_stands_and_not_the_line_that_was_given_up(company):
    made = Company(company, {'text': 'So:\n```py\nif a:\n    print("1. Add', 'cut': True}, {'text': '    print("1. Add")\n```'})
    thought, seen, _, flow = think(made)
    assert thought.text == seen[-1] == 'So:\n```py\nif a:\n    print("1. Add")\n```'
    assert [context.plain(m.parts[0].text) for m in made.asked[1].messages[1:]] == ['So:\n```py\nif a:\n', loop.GO_ON]
    assert not any('1. Add' in line for s in flow.steps if s['kind'] == 'said' for line in s['out'])


@pytest.mark.parametrize('pieces, shown', [
    (['Here:\n```py\nif a:\n    print('], 'Here:\n```py\nif a:\n'), (['```json\n{"name": "Da', '```js'], '```json\n'),
    (['```py\nif a:\n    pri', '```py\n    print(1)\n    pri'], '```py\nif a:\n    print(1)\n')], ids=['in a line of code', 'while it waits', 'after it'])
def test_an_answer_that_is_stopped_is_known_as_the_screen_had_it(pieces, shown):
    flow = flow_mod.Flow()
    for n, piece in enumerate(pieces, 1):
        flow.ask(n, 'x')
        flow.heard(piece)
        if n < len(pieces):
            flow.goes_on(None)
    flow.committed(stopped=True)
    assert flow_mod._words(flow.kept['wrote'], shown.strip())['state'] == 'same'


@pytest.mark.parametrize('name', ['anthropic', 'openai'])
def test_a_call_whose_arguments_can_not_be_read_is_asked_again_and_never_run(name):
    """Anthropic does not check them when they come as they are written. It says nothing about the model, so nobody else answers."""
    made = Company(name, {'text': 'I write it.', 'call': ('write', '{"text": "He said "yes" to it"}')}, {'text': '', 'call': ('write', '{"text": "x"}')}, {'text': 'Done.'})
    made.hand_over = lambda kind: pytest.fail('another model was asked')
    thought, seen, ran, _ = think(made)
    assert ran == [('write', {'text': 'x'})] and thought.text == 'Done.' and made.asked[0].messages == made.asked[1].messages


def test_with_no_round_left_the_answer_says_that_it_was_cut(company):
    thought, _, _, _ = think(Company(company, {'text': ONE, 'cut': True}, {'text': TWO, 'cut': True}), rounds=2)
    assert thought.text == f"{ONE}{TWO}\n\n{words('answer.cut')}" and words('answer.cut') == 'This answer reached its length limit here.'


def test_it_may_go_on_to_a_tool_and_the_words_before_it_stay_whole(company):
    thought, seen, ran, _ = think(Company(company, {'text': ONE + '\n', 'cut': True}, {'text': TWO, 'call': ('write', '{"text": "x"}')}, {'text': 'Written.'}))
    assert [name for name, _ in ran] == ['write'] and thought.text == f'{ONE}\n{TWO}\n\nWritten.' and seen[-1] == thought.text


def test_a_call_that_breaks_while_it_goes_on_is_tried_again_and_nothing_stands_twice(company):
    made = Company(company, {'text': ONE, 'cut': True}, {'text': 'dle of something else', 'broken': ai.InvalidResponseError('broken')}, {'text': TWO + THREE})
    thought, seen, _, _ = think(made)
    assert thought.text == seen[-1] == ONE + TWO + THREE
    assert made.asked[1].messages == made.asked[2].messages


def test_a_tool_call_that_was_cut_never_runs_and_is_asked_again_with_more_room(company):
    half, whole = '{"title": "Offer", "text": "All of it, from', '{"title": "Offer", "text": "The whole offer."}'
    made = Company(company, {'text': 'I write it now.', 'call': ('write', half), 'cut': True}, {'text': 'I write it.', 'call': ('write', whole)}, {'text': 'It is ready.'})
    if company == 'google':                                 # it leaves half a call out without a word: what it said is a cut answer
        made.answers[0]['text'] = ''
    thought, seen, ran, _ = think(made)
    assert ran == [('write', {'title': 'Offer', 'text': 'The whole offer.'})] and thought.text == 'It is ready.' and seen[-1] == 'It is ready.'
    assert [r.max_output_tokens for r in made.asked] == [loop.MAX_TOKENS, loop.MORE_TOKENS, loop.MAX_TOKENS]
    assert made.asked[0].messages == made.asked[1].messages and 'All of it' not in json.dumps(made.sent[-1])


@pytest.mark.parametrize('name', ['anthropic', 'openai'])
def test_a_call_cut_before_its_first_argument_is_not_a_call_without_any(name):
    made = Company(name, {'text': '', 'call': ('forget', ''), 'cut': True}, {'text': 'Nothing was forgotten.'})
    thought, _, ran, _ = think(made, tools=('forget',))
    assert not ran and thought.text == 'Nothing was forgotten.' and made.asked[1].max_output_tokens == loop.MORE_TOKENS


def test_when_thinking_took_all_the_room_it_is_asked_again_with_more(company):
    made = Company(company, {'text': '', 'cut': True}, {'text': 'Forty two.'})
    thought, _, _, _ = think(made)
    assert thought.text == 'Forty two.' and [r.max_output_tokens for r in made.asked] == [loop.MAX_TOKENS, loop.MORE_TOKENS]
    assert made.asked[0].messages == made.asked[1].messages


@pytest.mark.parametrize('nothing', ['', '\n    print('], ids=['thinking took all', 'an empty line and half a line of code'])
def test_when_it_goes_on_and_nothing_stands_of_that_call_it_is_made_again_with_more_room(company, nothing):
    begun = 'So:\n```py\nif a:\n'
    made = Company(company, {'text': begun + '    pri', 'cut': True}, {'text': nothing, 'cut': True}, {'text': '    print(1)\n```'})
    thought, seen, _, flow = think(made)
    assert thought.text == seen[-1] == begun + '    print(1)\n```'
    assert made.asked[1].messages == made.asked[2].messages and made.asked[2].max_output_tokens == loop.MORE_TOKENS
    flow.committed()
    assert flow_mod._words(flow.kept['wrote'], thought.text)['state'] == 'same', 'what stood before that call stands in the steps too'


def test_what_does_not_fit_even_then_ends_and_is_not_asked_for_ever(company):
    never = {'text': 'I write it now.', 'call': ('write', '{"text": "no end'), 'cut': True}
    if company == 'google':
        never = {'text': '', 'cut': True}
    made = Company(company, never, {**never})
    thought, _, ran, _ = think(made)
    assert not ran and len(made.asked) == 2
    assert thought.text == ('' if company == 'google' else f"I write it now.\n\n{words('answer.cut')}")


def test_an_answer_writes_48_000_tokens_in_all_and_then_says_that_it_reached_its_limit(company):
    made = Company(company, *({'text': f'Part {n} of a book without an end. ', 'cut': True} for n in range(12)))
    made.used = lambda request: request.max_output_tokens
    thought, seen, _, flow = think(made, rounds=12)
    assert [r.max_output_tokens for r in made.asked] == [16_000] * 3
    assert thought.text == ''.join(f'Part {n} of a book without an end. ' for n in range(3)).strip() + f"\n\n{words('answer.cut')}"
    assert seen[-1].strip() == thought.text.partition('\n\n')[0]
    # a call that was cut before anything stood is made again with more room, and that counts too
    made = Company(company, {'text': '', 'cut': True}, {'text': 'A beginning', 'cut': True}, {'text': 'never asked'})
    made.used = lambda request: request.max_output_tokens
    thought, _, _, _ = think(made, rounds=12)
    assert [r.max_output_tokens for r in made.asked] == [16_000, 32_000] and thought.text == f"A beginning\n\n{words('answer.cut')}"


def test_what_a_tool_was_called_for_does_not_count_against_the_answer_after_it(company):
    made = Company(company, *(x for n in range(3) for x in ({'text': f'{n}: {ONE}', 'cut': True}, {'text': TWO, 'cut': True}, {'text': '', 'call': ('write', '{"text": "x"}')})), {'text': 'Done.'})
    made.used = lambda request: request.max_output_tokens if request.messages else 0
    thought, _, ran, _ = think(made, rounds=12)
    assert len(ran) == 3 and thought.text.endswith('Done.') and len(made.asked) == 10


@pytest.mark.parametrize('circle', ['I am sorry, I can not find that in the list of the shop. ', '- Milk, 2 litres, from the farm in the valley\n- Bread, sliced\n',
                                    '\n'.join(f'Step {n}: open the box, look at part {n * 7} and close the box again.' for n in range(150)) + '\n'],
                         ids=['a sentence', 'a list', 'the whole answer from its beginning'])
def test_an_answer_that_goes_round_in_a_circle_ends_at_once(company, circle):
    long = circle * (9000 // len(circle) + 1)
    again = {'text': long, 'cut': True, 'pieces': 50}
    made = Company(company, {'text': long, 'cut': True}, *({**again} for _ in range(11)))
    given = []
    made.streamed = given.append
    thought, seen, _, flow = think(made, rounds=12)
    assert len(made.asked) == 2 and sum(given) < len(long) + 3600, 'the second call is left as soon as it is plain'
    assert thought.text == f"{long.strip()}\n\n{words('answer.cut')}" and seen[-1].strip() == long.strip()
    flow.committed()
    assert flow_mod._words(flow.kept['wrote'], long.strip())['state'] == 'same'


def test_it_ends_the_cut_line_and_begins_again_from_the_top(company):
    long = '\n'.join(f'Step {n}: open the box, look at part {n * 7} and close the box again.' for n in range(150))
    made = Company(company, {'text': long[:-20], 'cut': True}, {'text': long[-20:] + '\n\nThat was all of them, once more:\n' + long, 'cut': True, 'pieces': 50}, {'text': 'never asked'})
    thought, _, _, _ = think(made, rounds=12)
    assert len(made.asked) == 2 and thought.text == f"{long[:-20].strip()}\n\n{words('answer.cut')}"


def test_a_long_answer_with_much_alike_goes_on(company):
    """Rows and paragraphs that are alike and not the same are no circle, and neither is a short word that stood before."""
    rows = lambda a, b: ''.join(f'| {n} | A box of screws, zinc, 4 x 40 mm, packed by the hundred | {n * 3 % 17}.50 |\n' for n in range(a, b))  # noqa: E731
    made = Company(company, {'text': rows(0, 120), 'cut': True}, {'text': rows(120, 240), 'cut': True, 'pieces': 50}, {'text': rows(0, 2)})
    thought, _, _, _ = think(made)
    assert thought.text == (rows(0, 240) + rows(0, 2)).strip() and len(made.asked) == 3


def test_a_model_of_this_computer_keeps_its_own_room():
    made = Company('openai', {'text': 'I look.', 'call': ('write', '{"text": "x"}')}, {'text': 'Done.'})
    made.choice.local, made.feature = SimpleNamespace(), 'job'
    think(made)
    assert [r.max_output_tokens for r in made.asked] == [loop.LESS_TOKENS] * 2


@pytest.mark.parametrize('broken', [money.NoBudget(), money.NotCounted('x'), money.JobLimit()])
def test_what_there_is_stays_known_when_it_can_not_go_on(broken):
    """The month's budget, a job's limit: who called the loop still has the words that were written and paid."""
    with pytest.raises(type(broken)):
        think(Company('openai', {'text': ONE, 'cut': True}, {'text': '', 'broken': broken}))
    assert think.screen.thought.begun == ONE and think.screen.shown == ONE
    assert loop.ends_here(ONE) == f"{ONE}\n\n{words('answer.cut')}"


def test_a_chat_that_is_too_long_is_never_shortened_to_the_wish_to_go_on():
    asked = ai.Message.user('The question')
    tool = [ai.Message.assistant(ai.ToolCall('c', 'look', {})), ai.Message.user(ai.ToolResult('c', 'look', '{}'))]
    messages = [asked, *tool, *tool, ai.Message.assistant(ONE), ai.Message.user(ai.Text(loop.GO_ON, context=True))]
    assert loop._newer_half(messages)[0] is asked


def test_the_search_that_answers_itself_goes_on_too(monkeypatch):
    from services.mind import ask_web, openable, research
    monkeypatch.setattr(research, 'sources', lambda response: [])
    monkeypatch.setattr(openable, 'read', lambda ctx, url: True)
    monkeypatch.setattr(ask_web, 'request', lambda name, ctx, question, live, messages=None: ai.Request(
        model=name, messages=messages or [ai.Message.user('q')], max_output_tokens=ask_web.WORDS))
    code = ['```js\nlet a = 1\nlet total = 1', '```js\nlet total = 100\n```']
    for answers, text in (([ONE, TWO, THREE], ONE + TWO + THREE), (code, '```js\nlet a = 1\nlet total = 100\n```'),
                          ([f'{n} and {ONE}' for n in range(4)], ''.join(f'{n} and {ONE}' for n in range(4)) + f"\n\n{words('answer.cut')}")):
        made = Company('openai', *({'text': t, 'cut': t != answers[-1] or len(answers) == 4} for t in answers))
        plain = made.stream
        made.stream = lambda request, hold=None, fees=None, look=None, plain=plain: plain(request)
        ctx, said = SimpleNamespace(outside=[], aside=[], question='q'), []
        ctx.from_outside = lambda who, t, ctx=ctx: ctx.outside.append((who, t))
        got = asyncio.run(ask_web.answer(MODELS['openai'], made, ctx, 'q', {}, on_text=said.append, flow=flow_mod.Flow()))
        assert got == text and ''.join(said).strip() == text
        assert not made.answers, 'every answer was asked for'


def test_the_search_that_answers_itself_ends_a_circle_too(monkeypatch):
    from services.mind import ask_web, openable, research
    monkeypatch.setattr(research, 'sources', lambda response: [])
    monkeypatch.setattr(openable, 'read', lambda ctx, url: True)
    monkeypatch.setattr(ask_web, 'request', lambda name, ctx, question, live, messages=None: ai.Request(
        model=name, messages=messages or [ai.Message.user('q')], max_output_tokens=ask_web.WORDS))
    long = '- The shop in the valley opens at eight.\n- It closes at five.\n' * 80
    made = Company('openai', *({'text': long, 'cut': True} for _ in range(4)))
    plain = made.stream
    made.stream = lambda request, hold=None, fees=None, look=None: plain(request)
    ctx = SimpleNamespace(outside=[], aside=[], question='q')
    ctx.from_outside = lambda who, t: ctx.outside.append((who, t))
    got = asyncio.run(ask_web.answer(MODELS['openai'], made, ctx, 'q', {}, flow=flow_mod.Flow()))
    assert len(made.asked) == 2 and got.endswith(f"\n\n{words('answer.cut')}")
