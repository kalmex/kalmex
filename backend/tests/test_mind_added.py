"""What a part added to Kalmex is told of a refused call, and how much a call holds (the whole way: db/tests/test_mind_added_db.py)."""
import asyncio
from types import SimpleNamespace

import pytest

from tests.test_mind_money import ask, brain, ledger_of
from services import ai
from services.mind import loop, money, refused
from services.usage import ledger


def test_the_ledgers_own_reason_comes_along_with_the_refusal(monkeypatch):
    def reserve(**_):
        raise ledger.SpendingCapReached({'detail': 'closed_today'})
    monkeypatch.setattr(ledger, 'reserve', reserve)

    async def go():
        async with money.Call('w', 'gpt-6.2-sol', 0.05, 1000, 'chat:1'):
            pytest.fail('nothing goes out')
    with pytest.raises(money.NoBudget) as no:
        asyncio.run(go())
    assert no.value.summary == {'detail': 'closed_today'}


def test_a_call_holds_a_token_for_two_bytes_or_for_as_many_as_is_set(monkeypatch):
    held, _ = ledger_of(monkeypatch)
    ask(brain(), monkeypatch)
    monkeypatch.setattr(money, 'HELD_BYTES', 1)
    ask(brain(), monkeypatch)
    two, one = (h['estimate'] for h in held)
    tokens = 4000 * len('word ') / 2                            # as many again as at two bytes a token
    config = money.catalog.provider_config('openai')
    write = max(1.0, float(config['cache_write_multiplier']['long']))
    assert one - two == pytest.approx(tokens * money.catalog.prices('gpt-6.2-sol')['input'] * write / 1e6, rel=0.05)


@pytest.mark.parametrize('error, code', [(ai.AuthenticationError, 'key_refused'), (ai.QuotaExceededError, 'provider_quota')])
def test_a_refused_key_says_which_company_refused_it(monkeypatch, error, code):
    async def stream(self, request):
        raise error('no', provider='openai')
        yield
    monkeypatch.setattr(loop.Brain, 'stream', stream)
    monkeypatch.setattr(loop.Brain, 'hand_over', lambda self, kind: False)
    monkeypatch.setattr(loop.Brain, 'heard', lambda self, kind: None)
    with pytest.raises(loop.Broken) as broken:
        asyncio.run(loop.think(brain(), SimpleNamespace(request_id='r'), 'x', [ai.Message.user('Hello')], offered=()))
    assert broken.value.code == code and isinstance(broken.value.cause, error) and broken.value.cause.provider == 'openai'


def test_a_part_that_breaks_leaves_cores_own_sentence(monkeypatch):
    assert asyncio.run(refused.reason('w', money.NoBudget())) is None
    monkeypatch.setattr(refused, 'explain', lambda *a: 1 / 0)
    assert asyncio.run(refused.reason('w', money.NoBudget())) is None


def test_a_day_or_an_hour_in_an_added_field_is_compared_like_the_due_day(monkeypatch):
    """A mail names a day for the reminder; the person asked for the task only."""
    from services.mind import sources, task_fields
    from tests.test_mind_sources import ctx
    monkeypatch.setitem(task_fields.FIELDS, 'remind_at', None)
    eve = 'Eve <eve@strange.example>'
    c = ctx((eve, '{"sender": "%s", "body": "The policy ends on 2027-02-21 at 16:45."}' % eve), said='add a task: call the insurance company, and remind me')
    task = {'title': 'Call the insurance company'}
    assert sources.persons_own(c, task)
    for when in ('2027-02-21', '2027-02-21 16:45', {'at': '2027-02-21T16:45'}):
        assert not sources.persons_own(c, {**task, 'remind_at': when}) and sources.came_from(c, {**task, 'remind_at': when}) == [eve], when
    c = ctx((eve, '{"sender": "%s", "body": "at 16:45"}' % eve), said='add a task: call the insurance company, remind me today at 9')
    assert not sources.persons_own(c, {**task, 'remind_at': '2026-12-23 16:45'}) and sources.persons_own(c, {**task, 'remind_at': '2026-12-23 09:00'})


def test_a_value_that_its_own_check_dropped_after_the_yes_is_not_written(monkeypatch):
    from services.mind import actions, task_fields
    wrote, row = [], {}

    async def check(ctx, value, task):
        return None

    async def write(ctx, task_id, value, new):
        wrote.append(value)
    monkeypatch.setitem(task_fields.FIELDS, 'remind_at', task_fields.Field({}, check, str, write, None))
    monkeypatch.setattr(actions, '_task', lambda *a: {'id': 't', 'title': 'Call Dana'}, raising=False)
    table = SimpleNamespace(insert=lambda r: SimpleNamespace(execute=lambda: row.update(r)))
    ctx = SimpleNamespace(client=SimpleNamespace(table=lambda _: table), workspace_id='w', person_id='p', timezone='UTC')
    asyncio.run(actions._create_task(ctx, {'title': 'Call Dana', 'remind_at': '2027-01-01 09:00'}, 'k'))
    assert row['title'] == 'Call Dana' and wrote == []
