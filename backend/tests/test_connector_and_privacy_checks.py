"""The operator's switches keep a feature off when they say so or can not be read, and no text of a stranger holds up the server."""
from __future__ import annotations
import uuid
import pytest
from services import feature_flags as ff
from services.feature_flags import Flag


def snapshot(**flags):
    from dataclasses import replace
    return replace(ff.parse_snapshot({'flags': [], 'groups': []}), flags=flags)


def use_flags(monkeypatch, snap):
    store = ff.FlagStore(loader=lambda: snap, ttl=3600, first_wait=2, retry=60)
    monkeypatch.setattr(ff, 'store', store)


@pytest.mark.parametrize('flag', [Flag('agent_page_reading', enabled=False), Flag('agent_web_search', enabled=False)])
def test_the_operator_switches_can_still_turn_their_feature_off(flag, monkeypatch):
    use_flags(monkeypatch, snapshot(**{flag.key: flag}))
    assert ff.flag_on(flag.key, str(uuid.uuid4())) is False


def test_no_pattern_that_reads_a_strangers_text_backtracks_on_adversarial_text():
    """Each pattern of the modules that read mails, pages and messages against long caps, hex ids, licence keys, digits and spaces.
    A separate process with a hard limit: a hang fails, it does not hang the suite."""
    import subprocess
    import sys
    script = r'''
import re, time
from services import page_reader, web_search
from services.agent import recipients, trusted_links, words
from services.agent.evidence import values
from services.connectors import gmail
from services.mind import facts, inbox, mail, openable, sources
from services.stated_facts import forget_scan, terms
N = 20000
TEXTS = ['A' * N + 'a', 'AB12' * (N // 4) + 'a', 'AB ' * (N // 3) + 'a', '1' * N + 'a', '1 ' * (N // 2) + 'a',
         'deadbeef' * (N // 8), 'ABCD-EFGH-1234-' * (N // 15) + 'x', 'a@' * (N // 2), 'a.' * (N // 2),
         '4111 ' * (N // 5) + 'x', '-' * N, 'SHOUTING WORDS ALL IN CAPITALS ' * (N // 31)]
modules = (page_reader, web_search, recipients, trusted_links, words, values, gmail, facts, inbox, mail, openable, sources, forget_scan, terms)
patterns = {v for m in modules for v in vars(m).values() if isinstance(v, re.Pattern)} - {sources._ITEM}      # asked only of the start of a line
assert len(patterns) > 30
for p in patterns:
    for t in TEXTS:
        began = time.perf_counter()
        for _ in p.finditer(t):
            pass
        spent = time.perf_counter() - began
        assert spent < 1.5, (p.pattern[:60], t[:20], spent)
values.values_in('GMT')        # the first word in capitals reads the files of the time zones, once in a process: that is the disk and no pattern
for t in TEXTS:
    began = time.perf_counter()
    sources._ITEM.match(t)
    values.values_in(t[:4000])
    assert time.perf_counter() - began < 2.0, ('read', t[:20])
print('ok')
'''
    from pathlib import Path
    done = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parents[1], capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0 and 'ok' in done.stdout, done.stderr[-800:]


@pytest.mark.parametrize('key', ['agent_web_search', 'agent_page_reading'])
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
