"""Shared connector, receipt, funding and privacy checks."""
from __future__ import annotations
import asyncio
import uuid
from types import SimpleNamespace
import pytest
from services import feature_flags as ff
from services.feature_flags import Flag


def snapshot(**flags):
    from dataclasses import replace
    return replace(ff.parse_snapshot({'flags': [], 'groups': []}), flags=flags)


def use_flags(monkeypatch, snap):
    store = ff.FlagStore(loader=lambda: snap, ttl=3600, first_wait=2, retry=60)
    monkeypatch.setattr(ff, 'store', store)


@pytest.mark.parametrize('flag', [Flag('chat_approvals', enabled=False), Flag('agent_web_search', enabled=False)])
def test_the_operator_switches_can_still_turn_their_feature_off(flag, monkeypatch):
    use_flags(monkeypatch, snapshot(**{flag.key: flag}))
    assert ff.flag_on(flag.key, str(uuid.uuid4())) is False


@pytest.mark.parametrize('number', ['4111.1111.1111.1111', '4111\u00a01111\u00a01111\u00a01111', '4111_1111_1111_1111',
                                    '4111 **1111** 1111 1111', '4111\n1111\n1111\n1111', '4111-1111-1111-1111'])
def test_a_card_number_is_masked_however_its_groups_are_separated(number):
    from services.agent import sensitive
    masked = sensitive.mask('On file: ' + number + ' ok.', '')
    assert '1111' not in masked.replace('••••1111', ''), masked


@pytest.mark.parametrize('text', ['On 2026.11.09 at 12.30 we met.', 'Call 054-123-4567 or +972 54 123 4567.',
                                  'Dates 09/11/2026 12:30:15 and 10/11/2026.', 'Order 1234 5678 is ready.',
                                  'Invoices 4111 1111, 1111 1112 and 1234.', '1.2.3.4.5.6 version'])
def test_dates_phones_and_short_groups_are_not_masked(text):
    from services.agent import sensitive
    assert sensitive.mask(text, '') == text


def test_no_pattern_in_the_agent_backtracks_on_adversarial_text():
    """Each pattern of services/agent and the whole masker against long caps, hex ids, licence keys, digits and spaces,
    fed whole and one character at a time. A separate process with a hard limit: a hang fails, it does not hang the suite."""
    import subprocess
    import sys
    script = r'''
import asyncio, re, time
from services.agent.evidence import ladder
from services.agent import checks, recipients, release, sensitive
N = 20000
TEXTS = ['A' * N + 'a', 'AB12' * (N // 4) + 'a', 'AB ' * (N // 3) + 'a', '1' * N + 'a', '1 ' * (N // 2) + 'a',
         'deadbeef' * (N // 8), 'ABCD-EFGH-1234-' * (N // 15) + 'x', 'a@' * (N // 2), 'a.' * (N // 2),
         '4111 ' * (N // 5) + 'x', '-' * N, 'SHOUTING WORDS ALL IN CAPITALS ' * (N // 31)]
patterns = [v for m in (checks, recipients, release, sensitive) for v in vars(m).values() if isinstance(v, re.Pattern)]
patterns += [p for act in checks._acts('en')[0] for p in act[1:4] if p]
for p in patterns:
    for t in TEXTS:
        began = time.perf_counter()
        for _ in p.finditer(t):
            pass
        spent = time.perf_counter() - began
        assert spent < 1.5, (p.pattern[:60], t[:20], spent)
for t in TEXTS:
    began = time.perf_counter()
    sensitive.mask(t)
    assert time.perf_counter() - began < 2.0, ('mask', t[:20])
async def run(t, size):
    out = []
    async def emit(s):
        out.append(s)
    r = release.Release(emit)
    r.bind(lambda s, shown, before: ladder.Unit(sensitive.mask_after(shown[-ladder.CONTEXT:], s)))
    for i in range(0, len(t), size):
        await r.piece(t[i:i + size])
    await r.close()
for t in TEXTS:
    began = time.perf_counter()
    asyncio.run(run(t[:6000], 1))
    assert time.perf_counter() - began < 4.0, ('stream', t[:20])
print('ok')
'''
    from pathlib import Path
    done = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parents[1], capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0 and 'ok' in done.stdout, done.stderr[-800:]


def test_a_reservation_holds_side_by_side_calls_inside_the_limit():
    from services.agent.turn_budget import TurnBudget
    from services.usage.ledger import CapReached
    budget = TurnBudget(1.0, 20)
    budget.admit(0.6)
    with pytest.raises(CapReached):
        budget.admit(0.6)                    # the first has not settled: its reservation counts
    budget.settle(0.6, 0.1)
    budget.admit(0.6)
    assert round(budget.spent_usd, 2) == 0.1 and round(budget.held_usd, 2) == 0.6


def test_reading_a_picture_goes_through_the_turns_spending(monkeypatch):
    from services.agent.connectors import ToolContext, ToolFailed
    from services.agent.source_transcription import read_twice
    from services.agent.turn_budget import TurnBudget, VISION_USD
    from services.ai import router
    from services.ai.sealed import ModelText

    budget = TurnBudget(2 * VISION_USD, 20)
    admitted = asyncio.Event()
    held = []

    async def model_run(*args, **kwargs):
        held.append(budget.held_usd)
        if len(held) == 2:
            admitted.set()
        await admitted.wait()
        return SimpleNamespace(text=ModelText('{"fields":[],"tables":[],"text":["Menu"]}'), cost_usd=0.02,
                               response=SimpleNamespace(finish_reason='stop'))

    monkeypatch.setattr(router, 'run', model_run)
    ctx = ToolContext('w', 'p', 'c', budget=budget)
    assert asyncio.run(asyncio.wait_for(read_twice(ctx, object()), 3)).text == 'Menu'
    assert held == [VISION_USD, 2 * VISION_USD]
    assert budget.calls == 2 and budget.spent_usd == pytest.approx(0.04) and budget.held_usd == 0

    spent = TurnBudget(VISION_USD / 2, 20)
    with pytest.raises(ToolFailed):
        asyncio.run(read_twice(ToolContext('w', 'p', 'c', budget=spent), object()))
    assert len(held) == 2 and spent.calls == 0


@pytest.mark.parametrize('sep', ['\u2013', '\u2014', '\u200b', '\u200f', '/', ':', ', ', '\u2212', '\u00ad'])
def test_any_separator_class_between_card_groups_is_masked(sep):
    from services.agent import sensitive
    text = 'On file: ' + sep.join(['4111', '1111', '1111', '1111']) + ' ok.'
    assert sensitive.mask(text, '') != text


def test_digit_by_digit_separation_and_the_accepted_false_positive():
    from services.agent import sensitive
    spaced = '\u200b'.join('4111111111111111')
    assert sensitive.mask('card ' + spaced, '') != 'card ' + spaced
    # accepted: a dotted reference that passes Luhn is masked (see the comment in sensitive.py)
    assert sensitive.mask('Order 1234.5678.9012.3452 shipped.', '') != 'Order 1234.5678.9012.3452 shipped.'


STREAM_CARDS = ['4111 1111 1111 1111', '5500 0000 0000 0004', '4012 8888 8888 1881', '4242 4242 4242 4242',
                '5555 5555 5555 4444', '4000 0566 5566 5556', '5105 1051 0510 5100', '4111-1111-1111-1111']


LIST_OF_CARDS = '\n'.join(STREAM_CARDS) + '\nok.'


TABLE_ROW = '4111 1111 1111 1111 | 2,500.00 | APPROVED | NEXT ROW HERE ' * 8 + 'done.'


ALL_CARDS = ['4111 1111 1111 1111', '5500-0000-0000-0004', '4012.8888.8888.1881', '4242 4242 4242 4242',
             '5555_5555_5555_4444', '3782 822463 10005', '4000\u200b0566\u200b5566\u200b5556', '4111 **1111** 1111 1111',
             '4111111111111111', '4242\u00a04242\u00a04242\u00a04242', '4111/1111/1111/1111', '4111, 1111, 1111, 1111']


@pytest.mark.parametrize('text', ['ACCOUNT 87654321 4111111111111111', 'Order 50 4111111111111111',
                                  'IL62 0108 0000 0009 9999 999 4111 1111 1111 1111', '1234 4111 1111 1111 1111',
                                  '2026 4111 1111 1111 1111', '504111111111111111'])
def test_a_number_before_a_card_never_hides_it(text):
    from services.agent import sensitive
    assert '4111' not in sensitive.mask(text, '').replace('••••', '#').replace('#1111', '') or '#4111' in sensitive.mask(text, '')
    assert not sensitive.find_cards(sensitive.mask(text, ''))
    assert '1111 1111' not in sensitive.mask(text, '')


@pytest.mark.parametrize('text', ['phone 054-1234567 and 052-7654321', 'account 5 phone 054-1234567', 'On 2026-11-09 at 12:30',
                                  'Total 1,234.56, 7,890.12 and 3,456.78', '09/11/2026 10/11/2026 11/11/2026',
                                  '| 2,500.00 | 1,200.50 | 300.00 | 7.50 |', '+972 54 123 4567'])
def test_dates_phones_and_amounts_stay(text):
    from services.agent import sensitive
    assert sensitive.mask(text, '') == text


PLAIN_GROUPINGS = ['4222 2222 22222', '6304 000000 000000000', '411 111 111 111 1111', '41111 11111 111111',
                   '4111 1111 11111111', '411111 111111 1111', '4111-111111-111111', '378 282 246 310 005',
                   '630400 0000000000000']


@pytest.mark.parametrize('text', ['2026-11-09 2026-11-10 2026-11-11', '09-11-2026 10-11-2026', 'phone 054-1234567 052-7654321',
                                  '+972 54 123 4567 +972 52 765 4321', 'Total 2,500 3,400 1,200 7,800 9,100 ok', '12 30 14 45'])
def test_plain_spaced_dates_phones_and_short_lists_stay(text):
    from services.agent import sensitive
    assert sensitive.mask(text, '') == text


@pytest.mark.parametrize('key', ['agent_web_search', 'chat_approvals'])
def test_unreadable_or_broken_flags_keep_a_switch_off(key, monkeypatch):
    def boom():
        raise RuntimeError('database away')
    monkeypatch.setattr(ff, 'store', ff.FlagStore(loader=boom, ttl=3600, first_wait=0.2, retry=60))
    assert ff.flag_on(key, str(uuid.uuid4())) is False
    monkeypatch.setattr(ff, 'store', ff.FlagStore(loader=lambda: ff.parse_snapshot({'groups': []}), ttl=3600, first_wait=0.2, retry=60))
    assert ff.flag_on(key, str(uuid.uuid4())) is False, 'no flags list'
    broken = ff.parse_snapshot({'flags': [{'key': key, 'enabled': 'broken'}], 'groups': []})
    monkeypatch.setattr(ff, 'store', ff.FlagStore(loader=lambda: broken, ttl=3600, first_wait=0.2, retry=60))
    assert ff.flag_on(key, str(uuid.uuid4())) is False and key not in ff.store.for_workspace(str(uuid.uuid4()))
