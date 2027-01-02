"""The monthly cap holds before a call of the loop goes out (the whole way, with the words the person reads:
db/tests/test_mind_db.py test_stop_keeps_the_words_and_the_month_cap_stops_before_the_call)."""
import asyncio
import threading
from types import SimpleNamespace

import pytest

from services import ai
from services.ai import pauses
from services.mind import context, loop, money
from services.usage import ledger


@pytest.mark.parametrize('refusal, becomes', [('cap', money.NoBudget), ('away', money.NotCounted)])
def test_no_call_goes_out_when_the_month_is_used_up_or_the_ledger_can_not_count(monkeypatch, refusal, becomes):
    sent = []

    def reserve(**_):
        raise ledger.SpendingCapReached('The monthly AI budget is used up') if refusal == 'cap' else TimeoutError()
    monkeypatch.setattr(ledger, 'reserve', reserve)

    async def go():
        async with money.Call('w', 'gpt-6.2-sol', 0.05, 1000, 'chat:1'):
            sent.append(1)
    with pytest.raises(becomes):
        asyncio.run(go())
    assert not sent


def exchange(n, reads):
    """An earlier message with this many reads kept. -> (its row, what it kept)"""
    call = {'name': 'read_mail', 'args': {}, 'result': 'word ' * 800}
    return {'id': str(n), 'seq': n, 'message': 'Look', 'answer': {'text': 'Done.'}}, {'steps': [{'say': '', 'calls': [call] * reads}], 'say': 'Done.'}


def test_a_chat_full_of_reads_becomes_a_summary_and_then_rests():
    chat = [exchange(n, 5) for n in range(20)]                      # about 5,000 tokens each, nearly all of it reads
    sizes = [context.size_of(*x) for x in chat]
    prepared = lambda n: context.Prepared((), [], sum(sizes[n:]), [r for r, _ in chat[n:]], [], sizes=sizes[n:])  # noqa: E731
    old = context.older_part(prepared(0))
    left = sum(sizes[len(old):])
    assert old and context.NEWEST_TOKENS <= left < context.CHAT_TOKENS
    assert context.older_part(prepared(len(old))) == []             # the next message pays for no other summary


def ledger_of(monkeypatch, wait=None):
    held, settled = [], []

    def reserve(**given):
        if wait:
            wait.wait(5)
        held.append(given)
        return SimpleNamespace(id=given['entry_id'])

    def settle(entry, **given):
        settled.append((entry.id, given))
    monkeypatch.setattr(ledger, 'reserve', reserve)
    monkeypatch.setattr(ledger, 'settle', settle)
    return held, settled


def test_a_stop_while_the_hold_is_on_its_way_costs_nothing(monkeypatch):
    lands = threading.Event()
    held, settled = ledger_of(monkeypatch, lands)

    async def go():
        async def call():
            async with money.Call('w', 'gpt-6.2-sol', 0.05, 1000, 'chat:1'):
                pytest.fail('nothing goes out after a stop')
        task = asyncio.create_task(call())
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        lands.set()
        for _ in range(100):
            if settled:
                break
            await asyncio.sleep(0.02)
    asyncio.run(go())
    (entry, how), = settled
    assert entry == held[0]['entry_id'] and how['cost'] == 0 and how['basis'] == 'measured' and how['reason'] == 'never sent'


def brain(**more):
    return loop.Brain(SimpleNamespace(model='gpt-6.2-sol', provider='openai', effort=None, local=None), lambda p: 'k', 'w', 'p', 'chat:1', **more)


def ask(who, monkeypatch, sent=True, fails=None, room=1000):
    """One call of the loop at a stand-in of the company. -> what it was given"""
    given = {}

    async def stream_events(request, *, progress=None, **more):
        given.update(more, room=request.max_output_tokens)
        progress.sent = sent
        if fails:
            raise fails
        yield ai.StreamEvent('text', text='Hi')
    monkeypatch.setattr('services.ai.client.stream_events', stream_events)

    async def go():
        async for _ in who.stream(ai.Request(model='gpt-6.2-sol', messages=(ai.Message.user('word ' * 4000),), max_output_tokens=room)):
            pass
        await asyncio.gather(*(c.settled for c in who.calls))
    asyncio.run(go())
    return given


def test_a_job_holds_what_a_message_holds_and_the_ledger_knows_what_the_text_really_costs(monkeypatch):
    held, _ = ledger_of(monkeypatch)

    async def free(usd, least):
        assert 0 < least <= usd
    ask(brain(), monkeypatch)
    ask(brain(feature='job', before_call=free), monkeypatch)
    chat, job = held
    assert chat['estimate'] == job['estimate']
    assert 0 < chat['input_estimate'] < chat['estimate'] / 2        # charged when nobody says how the call ended


@pytest.mark.parametrize('limit', ['the month', 'the job'])
@pytest.mark.parametrize('left, room', [('enough for all of it', loop.MAX_TOKENS), ('enough for the smaller', loop.LESS_TOKENS), ('less than that', None)])
def test_what_was_possible_with_the_smaller_room_is_not_refused_for_the_larger(monkeypatch, limit, left, room):
    held, settled = ledger_of(monkeypatch)
    ask(brain(), monkeypatch, room=loop.MAX_TOKENS)
    ask(brain(), monkeypatch, room=loop.LESS_TOKENS)
    large, small = (h['estimate'] for h in held)
    most = {'enough for all of it': large, 'enough for the smaller': (large + small) / 2, 'less than that': small / 2}[left]
    held.clear()
    settled.clear()
    plain, least = ledger.reserve, []

    def reserve(**given):
        if given['estimate'] > most and limit == 'the month':
            raise ledger.SpendingCapReached('The monthly AI budget is used up')
        return plain(**given)
    monkeypatch.setattr(ledger, 'reserve', reserve)

    async def before_call(usd, needs):
        least.append(needs)
        if usd > most:
            raise money.JobLimit()
    who = brain(before_call=before_call) if limit == 'the job' else brain()
    if room is None:
        with pytest.raises(money.JobLimit if limit == 'the job' else money.NoBudget):
            ask(who, monkeypatch, room=loop.MAX_TOKENS)
        assert not held and not who.calls
        return
    assert ask(who, monkeypatch, room=loop.MAX_TOKENS)['room'] == room
    assert [h['estimate'] for h in held] == [large if room == loop.MAX_TOKENS else small] and len(settled) == 1, 'held once, for what was asked'
    assert set(least) <= {small}, 'a job keeps back what its next calls need, not what they may take'


def test_only_the_first_room_gives_way(monkeypatch):
    """More room was asked for because less did not do: with less, the same would be paid again and cut again."""
    def reserve(**_):
        raise ledger.SpendingCapReached('The monthly AI budget is used up')
    asked = []
    monkeypatch.setattr(ledger, 'reserve', lambda **given: asked.append(given) or reserve())
    with pytest.raises(money.NoBudget):
        ask(brain(), monkeypatch, room=loop.MORE_TOKENS)
    assert len(asked) == 1


def test_every_model_can_write_the_most_that_is_asked_for():
    from services.ai import catalog
    assert min(m['max_output_tokens'] for m in catalog.data()['models'].values()) >= loop.MORE_TOKENS


def test_background_work_never_takes_the_connections_of_the_chat(monkeypatch):
    from services.provider_http import get
    ledger_of(monkeypatch)
    limits = {}

    def client(background):
        async def go():
            limits[background] = get(background=background)._transport._pool._max_connections
        asyncio.run(go())
    client(False)
    client(True)
    assert limits[False] > 8
    assert ask(brain(), monkeypatch).get('http') is None
    marked = []
    monkeypatch.setattr(ai, 'background_http', lambda: 'background')
    assert ask(brain(feature='job'), monkeypatch)['http'] == 'background'
    monkeypatch.setattr(pauses, 'mark', marked.append)
    monkeypatch.setattr('services.ai.selection.handover', lambda choice, out: SimpleNamespace(model=None))
    for sent in (False, True):                                      # one that never left says nothing about the model
        who = brain()
        with pytest.raises(ai.ProviderError):
            ask(who, monkeypatch, sent=sent, fails=ai.ProviderTimeoutError('no connection was free', provider='openai'))
        who.hand_over('timeout')
        assert marked == (['gpt-6.2-sol'] if sent else [])


def test_a_summary_that_was_cut_is_kept_and_not_paid_for_again(monkeypatch):
    from services.mind import talk
    kept = []

    async def stream(request):
        assert 'words' in request.system
        yield ai.StreamEvent('done', response=SimpleNamespace(finish_reason='length', text='Ada wants two boxes and'))

    async def nothing(*_):
        return {}, []
    monkeypatch.setattr(context, '_steps', lambda *_: {})
    monkeypatch.setattr(context, '_older', nothing)
    writer = SimpleNamespace(record=SimpleNamespace(client=None), ctx=SimpleNamespace(workspace_id='w', conversation_id='c'),
                             brain=SimpleNamespace(choice=SimpleNamespace(model='gpt-6.2-sol', effort=None), stream=stream),
                             _keep=lambda part, what: kept.append((part, what)))
    asyncio.run(talk.Writer._summarise(writer, [exchange(1, 0)[0]]))
    (part, what), = kept
    assert part == 'mind_summary' and what['text'] == 'Ada wants two boxes and' and what['upto'] == 1
