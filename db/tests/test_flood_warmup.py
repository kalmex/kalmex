"""Deterministic flood guard tests; no performance measurements or live providers."""
import statistics

import pytest

from db.load import test_flood as flood


def test_warmup_fixed_normal_traffic_and_discards_latency(monkeypatch):
    calls, sleeps = [], []
    monkeypatch.setattr(flood.time, 'sleep', sleeps.append)

    def get(person, workspace):
        calls.append((person, workspace))
        return 200, 999.0  # even huge cold latencies must not inflate either reference

    assert flood.warm_up(get, 'a', 'wa', 'b', 'wb') is None
    assert calls == [('a', 'wa'), ('b', 'wb')] * 60
    assert sleeps == [1.0] * 60


@pytest.mark.parametrize('failed_person', ['a', 'b'])
def test_warmup_errors_are_not_retried_or_hidden(monkeypatch, failed_person):
    monkeypatch.setattr(flood.time, 'sleep', lambda _: None)
    calls = []

    def get(person, workspace):
        calls.append(person)
        return (429 if person == failed_person else 200), 0.01

    with pytest.raises(AssertionError, match='warm-up request failed'):
        flood.warm_up(get, 'a', 'wa', 'b', 'wb')
    assert calls.count(failed_person) == 1


@pytest.mark.parametrize('starved', [False, True])
def test_warmed_flood_still_rejects_b_starvation(monkeypatch, starved):
    monkeypatch.setattr(flood.time, 'sleep', lambda _: None)
    # Cold requests are deliberately slower than even the starvation below.
    # Counting them in the reference would incorrectly accept the mutant.
    flood.warm_up(lambda *_: (200, 1.0), 'a', 'wa', 'b', 'wb')
    quiet = [0.020] * 200
    # Simulate loss of fair scheduling: all B responses succeed, but 10% wait
    # behind A's queue for 200 ms. This must fail on latency alone.
    during = [(200, 0.020)] * 270 + [(200, 0.200 if starved else 0.020)] * 30
    within, share = flood.on_time(during, statistics.quantiles(quiet, n=20)[18])
    report = {'a_answers': {'429': 1000}, 'b_errors': 0,
              'b_requests_during_the_flood': len(during),
              'b_within_20_percent_of_interleaved_normal_percent': share,
              'b_counting_against_a': 403, 'counters_through_rest': 404}
    if starved:
        assert (within, share) == (270, 90.0)
        with pytest.raises(AssertionError):
            flood.assert_flood_result(report, 300)
    else:
        assert (within, share) == (300, 100.0)
        flood.assert_flood_result(report, 300)
