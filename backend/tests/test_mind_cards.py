"""The place of a card: given by the call that asked for it, and the one thing its order is read from."""
import asyncio
from types import SimpleNamespace

from services.brain import stream
from services.mind import actions, loop, tools


def row(aid, turn, at, place=None):
    return {'id': aid, 'turn_id': turn, 'created_at': at, 'payload': {'tool': 'create_task', 'content': {}, **({} if place is None else {'place': place})}}


def test_each_call_of_an_answer_has_its_place_and_all_run_side_by_side(monkeypatch):
    got, running, most = [], 0, 0

    async def run(name, args, ctx):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(.05 / (1 + args['n']))
        running -= 1
        got.append((args['n'], actions.PLACE.get()))
        return {'n': args['n']}
    monkeypatch.setattr(tools, 'run', run)
    ctx, brain = SimpleNamespace(outside=[], facts=()), SimpleNamespace(tag='t')

    async def answer():
        await asyncio.gather(*(loop._call(SimpleNamespace(id=str(n), name='today', arguments={'n': n}), ctx, brain, place=n) for n in range(3)))
        await loop._call(SimpleNamespace(id='9', name='today', arguments={'n': 9}), ctx, brain)
    asyncio.run(answer())
    assert got[:3] != sorted(got[:3]) and sorted(got[:3]) == [(0, 0), (1, 1), (2, 2)] and most == 3
    assert got[3] == (9, None), 'a call without a place takes none from the one before it'


def test_the_newest_message_first_and_its_cards_as_they_stand():
    rows = [row('new', 'q2', '09:05', 0), row('ink', 'q1', '09:03', 1), row('vaskel', 'q1', '09:02', 0), row('press', 'q1', '09:01', 2),
            row('old b', 'q0', '08:02'), row('old a', 'q0', '08:01')]
    assert [r['id'] for r in actions.in_order(rows)] == ['new', 'vaskel', 'ink', 'press', 'old a', 'old b']


def test_the_state_of_a_chat_gives_the_cards_of_an_answer_in_their_order():
    state = stream.initial_state()
    for seq, (rid, aid, place) in enumerate((('q1', 'press', 2), ('q1', 'vaskel', 0), ('q2', 'late', 0), ('q1', 'ink', 1)), 1):
        state = stream.apply(state, {'seq': seq, 'type': 'action.opened', 'request_id': rid, 'data': {'action_id': aid, 'place': place}})
    assert list(state['actions']) == ['vaskel', 'ink', 'press', 'late']
